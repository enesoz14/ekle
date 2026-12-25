"""Dava oturumu (`CaseSession`): masaüstü arayüzü ile dış istemcilerin (MCP) ortak motoru.

Amaç: iş akışını tek bir durum nesnesi üzerinden yürütmek. Var olan davranış
KOPYALANMAZ; her adım `EkleController` üzerindeki ilgili yönteme devredilir.
Bu modül bilinçli olarak PyQt6'ya (ve hiçbir ağ kütüphanesine) bağlı değildir.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Optional, TypeVar

from src import features
from src import gunluk_maske
from src.gunluk_maske import gizli_hata
from src.models.schemas import (
    DELIL_EK_CEVAPLARI,
    DEVAM_CEVAPLARI,
    CaseSessionState,
    ClientDocument,
    DecisionOutcome,
    ExportMode,
    ExportResult,
    ExternalDecision,
    ExternalDecisionKind,
    MatchEvidence,
    MatchResult,
    MatchStatus,
    MatchingReport,
    PetitionAnalysis,
    PetitionAnnex,
    SessionStage,
    TranslationResult,
)
from src.parsers.client_folder_indexer import find_duplicate_groups
from src.plat import dosya as _plat_dosya
from src.ui.controller import (
    Q_CANDIDATE, Q_DELIL_EK, Q_DEVAM, Q_FOREIGN, Q_NUMBERING, Q_SUGGEST, Q_TABLE, EkleController, gecerli_onceki_son,
)
from src.version import APP_VERSION

log = logging.getLogger("ekle.session")

# Ön koşul hatası mesajları: istenen en erken aşamanın Türkçe karşılığı
_REQUIRE_MSG: dict[SessionStage, str] = {
    SessionStage.OPENED: "Bu adım için önce dava açılmalı (dilekçe ve müvekkil klasörü seçilmeli).",
    SessionStage.ANALYZED: "Bu adım için önce dilekçe analiz edilmeli.",
    SessionStage.DECIDED: "Bu adım için önce analiz kararları verilmeli.",
    SessionStage.INDEXED: "Bu adım için önce ek belgeler okunmalı.",
    SessionStage.MATCHED: "Bu adım için önce ekler belgelerle eşleştirilmeli.",
}


# Dış kararlar iki gruba ayrılır; ikisi AYNI çağrıda karıştırılamaz (aşama ön koşulları farklı).
_ESLESME_TURLERI = frozenset({
    ExternalDecisionKind.ASSIGN,
    ExternalDecisionKind.UNASSIGN,
    ExternalDecisionKind.REPLACE,
    ExternalDecisionKind.ADD_ANNEX,
    ExternalDecisionKind.SET_TRANSLATE,
})
_DILEKCE_TURLERI = frozenset({
    ExternalDecisionKind.APPLY_NUMBERING_FIX,
    ExternalDecisionKind.ADD_TABLE,
    ExternalDecisionKind.FOREIGN_ANSWER,
    ExternalDecisionKind.ACCEPT_SUGGESTIONS,
    ExternalDecisionKind.DELIL_EK_ANSWER,
})


_M = TypeVar("_M")


def _kopya(model: Optional[_M]) -> Optional[_M]:
    """Pydantic modelinin derin kopyası (`None` → `None`); durum nesnesiyle takma ad kurulmaz."""
    return None if model is None else model.model_copy(deep=True)


def _gecerli_delil_ek(cevap: Optional[str]) -> Optional[str]:
    """Kayıtlı "Delil/Ek dizisi" cevabı geçerli değilse (bozuk/eski dosya) None: cevap yok sayılır."""
    return cevap if isinstance(cevap, str) and cevap in DELIL_EK_CEVAPLARI else None


def _gecerli_devam(cevap: Optional[str]) -> Optional[str]:
    """Kayıtlı "ekler EK-k'dan başlıyor" cevabı geçerli değilse (bozuk/eski dosya) None: cevap yok sayılır."""
    return cevap if isinstance(cevap, str) and cevap in DEVAM_CEVAPLARI else None


def _dilekce_mesaji(karar: ExternalDecision) -> str:
    """Dilekçe kararı için kullanıcıya gösterilecek kısa Türkçe sonuç metni."""
    tur = karar.kind
    if tur is ExternalDecisionKind.APPLY_NUMBERING_FIX:
        return "Ek numaraları düzeltildi." if karar.value else "Numara düzeltmesi uygulanmadı."
    if tur is ExternalDecisionKind.ADD_TABLE:
        return "Delil tablosu eklenecek." if karar.value else "Delil tablosu eklenmeyecek."
    if tur is ExternalDecisionKind.FOREIGN_ANSWER:
        n_aday = sum(1 for _, k in karar.foreign_keys if k < 0)   # K3: negatif ikinci öğe = aday atıf anahtarı
        n_supheli = len(karar.foreign_keys) - n_aday
        if n_aday:
            return f"{n_supheli} şüpheli atıf ve {n_aday} aday atıf bu dilekçenin eki sayıldı."
        return f"{n_supheli} şüpheli atıf bu dilekçenin eki sayıldı."
    if tur is ExternalDecisionKind.ACCEPT_SUGGESTIONS:
        return "Önerilen ekler kabul edildi." if karar.value else "Önerilen ekler kabul edilmedi."
    if tur is ExternalDecisionKind.DELIL_EK_ANSWER:
        return ("Delil ve Ek numaraları iki ayrı dizi sayıldı." if karar.delil_ek == "ayri"
                else "Delil ve Ek numaraları tek dizi sayıldı.")
    return "Karar uygulandı."


def _asama_indir(asama: SessionStage, en_cok: SessionStage) -> SessionStage:
    """Aşamayı `en_cok` sınırının ötesine taşımaz (eksik veriyle yüklemede kullanılır)."""
    sira = list(SessionStage)
    return sira[min(sira.index(asama), sira.index(en_cok))]


# D1/KUSUR-1: çalışma kopyaları silinmiş oturumda klasörün yeniden okunması gerekir.
# Uyarı metni burada tek yerde tutulur; `MainWindow.open_saved_case` metni görünce
# yeniden okumayı GERÇEKTEN yapar (sadece uyarı vermekle kalmaz).
YENIDEN_OKUMA_UYARISI = "Çalışma kopyaları bulunamadı; klasör yeniden okunacak."

# D5/KUSUR-9: aşama MATCHED/EXPORTED ama eşleşme verisi yoksa dosya TUTARSIZDIR. Böyle bir dosya
# açılsaydı ağaç boş kalır, `assign` gibi düzeltmeler `AttributeError` ile çökerdi. Bu yüzden
# yükleme reddedilir (durum uygulanmaz) ve `MainWindow.open_saved_case` bu metni görüp uyarır.
TUTARSIZ_OTURUM_UYARISI = (
    "Kayıtlı dava açılmadı: dosya tutarsız — eşleştirme aşaması kaydedilmiş ama eşleşme verisi "
    "yok. Ekleri 'Tara ve Eşleştir' ile yeniden oluşturup davayı yeniden kaydedin.")


# K4: dilekçe paragraf dizini düzeni değişti (gövde + tablo + sdt + dipnot + metin kutusu). Eski düzenle kaydedilmiş
# oturumda tablo/içerik denetimi/dipnot/metin kutusu içeren bir Word dilekçesinin paragraf anahtarları (yabancı/aday atıf
# cevapları, ek konumları) kayabilir; dilekçe yeniden analiz edilir ve bu cevaplar yeniden sorulur.
PARAGRAF_DUZENI_UYARISI = (
    "Bu oturum eski dilekçe okuma düzeniyle kaydedilmişti ve dilekçede tablo, içerik denetimi, dipnot ya da metin "
    "kutusu var: dilekçe yeniden analiz edildi; şüpheli/aday atıf cevaplarınız ve sonraki adımlar yeniden istenecek.")


def _paragraf_duzeni_eski_mi(durum: CaseSessionState) -> bool:
    """Kayıtlı analiz K4 öncesi paragraf düzeniyle üretilmiş ve bu Word dilekçesi için düzen gerçekten farklı mı?"""
    from src.parsers.docx_paragraphs import legacy_layout_differs
    from src.parsers.petition_analyzer import PARAGRAPH_MAP_VERSION

    analizler = [a for a in (durum.original_analysis, durum.analysis) if a is not None]
    if not analizler or all(a.paragraph_map_version >= PARAGRAPH_MAP_VERSION for a in analizler):
        return False
    yol = Path(_plat_dosya.erisim_yolu(durum.petition_path)) if durum.petition_path is not None else None
    if yol is None or yol.suffix.lower() != ".docx":
        return False
    try:
        return legacy_layout_differs(yol)
    except Exception:  # noqa: BLE001 — okunamayan dilekçe: güvenli tarafta kal, yeniden analiz denensin
        return True


def _paragraf_duzenini_yenile(durum: CaseSessionState) -> None:
    """Eski düzenle kaydedilmiş analizi atar: dilekçe (yapay zekâsız, kural yoluyla) yeniden analiz edilir; yabancı/aday
    cevapları, kararlar, belge indeksi ve eşleştirme geçersiz sayılır; aşama en çok ANALYZED olur."""
    from src import pipeline

    okunan = Path(durum.petition_path)
    if _plat_dosya.uzun_mu(okunan) and durum.output_dir is not None:
        okunan = _plat_dosya.kisa_kopya(okunan, Path(durum.output_dir) / "_calisma", en_uzun_ad=50)
    taze = pipeline.analyze_step(okunan, False, delil_modu=_gecerli_delil_ek(durum.delil_ek_cevabi),
                                 onceki_son_ek_no=gecerli_onceki_son(durum.onceki_son_ek_no),
                                 devam_cevabi=_gecerli_devam(durum.devam_cevabi))
    durum.original_analysis = taze
    durum.analysis = taze.model_copy(deep=True)
    durum.base_petition, durum.current_petition = okunan, durum.petition_path
    durum.apply_fix = False
    durum.add_table = False
    durum.added_annex_numbers = []
    durum.include_foreign = []
    durum.documents = []
    durum.matching = None
    durum.translations = {}
    durum.custom_segment_ids = []
    durum.remainder_segment_ids = []
    durum.stage = _asama_indir(durum.stage, SessionStage.ANALYZED)


class CaseSession:
    """Bir dava çalışmasının durumu ve adımları (denetleyiciyi sarar)."""

    def __init__(self, engine: Optional[EkleController] = None, use_llm: bool = True,
                 ocr: bool = True, threshold: float = 60.0) -> None:
        # Denetleyici verilmezse kendi denetleyicimizi kurarız; verilirse AYNI nesne kullanılır
        # (arayüz bileşenleri aynı denetleyiciyi tutmaya devam eder).
        self.engine: EkleController = engine if engine is not None else EkleController(use_llm, ocr, threshold)
        self.stage: SessionStage = SessionStage.NEW
        # Dış istemciden gelen ve başarıyla uygulanan kararlar (denetim izi).
        self.decision_log: list[ExternalDecision] = []

    # ------------------------------------------------------------------ yardımcı
    def _require(self, *stages: SessionStage) -> None:
        """Verilen aşamalardan EN ERKENİNE ulaşılmış olmasını ister.

        Aşama sırası `SessionStage` tanımındaki sıradır; ör. ``_require(SessionStage.OPENED)``
        çağrısı ANALYZED/MATCHED gibi sonraki aşamalarda da geçerlidir.
        """
        if not stages:
            return
        sira = list(SessionStage)
        gerekli = min(stages, key=sira.index)
        if sira.index(self.stage) < sira.index(gerekli):
            raise ValueError(_REQUIRE_MSG.get(
                gerekli, f"Bu adım için önce {gerekli.value} aşamasına gelinmeli."))

    def _yukselt(self, asama: SessionStage) -> None:
        """Aşamayı en az `asama`ya çıkarır (geri alma yapmaz)."""
        sira = list(SessionStage)
        if sira.index(self.stage) < sira.index(asama):
            self.stage = asama

    def _arayuzden_devral(self) -> None:
        """Arayüz dilekçe/klasörü doğrudan denetleyiciye yazdıysa aşamayı OPENED'a çeker.

        `MainWindow` dosya seçiminde `engine.petition/client_folder` alanlarını kendisi
        doldurur (`open_case` çağırmaz); oturum aşaması NEW kalmış olsa da dava açılmış
        sayılır. Hiçbiri seçilmemişse hiçbir şey yapılmaz (ön koşul hatası korunur).
        """
        if self.stage is not SessionStage.NEW:
            return
        if self.engine.petition is not None and self.engine.client_folder is not None:
            self.stage = SessionStage.OPENED

    # -------------------------------------------------------------------- açma
    def open_case(self, petition: Path | str, folder: Path | str,
                  output_dir: Optional[Path | str] = None) -> None:
        """Dilekçeyi ve müvekkil klasörünü bağlar, oturumu OPENED aşamasına alır."""
        petition = Path(petition)
        folder = Path(folder)
        if not os.path.isfile(_plat_dosya.erisim_yolu(petition)):
            raise ValueError(f"Dilekçe dosyası bulunamadı: {petition}")
        if not os.path.isdir(_plat_dosya.erisim_yolu(folder)):
            raise ValueError(f"Müvekkil klasörü bulunamadı: {folder}")

        eski_yol, eski_klasor = self.engine.petition, self.engine.client_folder
        if eski_klasor is not None and Path(eski_klasor) != folder:
            # P1/S25: farklı klasör = farklı dava; önceki davanın "önceki dilekçenin son ek no" ayarı taşınmaz
            self.engine.onceki_son_ek_no, self.engine.devam_cevabi = 0, None
        elif eski_yol is not None and Path(eski_yol) != petition:
            self.engine.devam_cevabi = None   # aynı dava, başka dilekçe: "EK-k'dan başlıyor" sorusu yeniden sorulabilir
        self.engine.petition = petition
        self.engine.client_folder = folder
        if output_dir is None:
            self.engine.output_dir = self.engine.default_output_dir()
        else:
            self.engine.output_dir = Path(output_dir)
        self.stage = SessionStage.OPENED
        log.info("Dava açıldı: dilekçe=%s, klasör=%s", petition.name, folder.name)

    # ------------------------------------------------------------------ analiz
    def analyze(self, progress=None, cancel=None) -> PetitionAnalysis:
        """Dilekçeyi analiz eder (`EkleController.analyze_petition`) ve ANALYZED'a geçer."""
        self._arayuzden_devral()
        self._require(SessionStage.OPENED)
        analiz = self.engine.analyze_petition(progress, cancel)
        self.stage = SessionStage.ANALYZED
        log.info("Dilekçe analiz edildi: %d ek", len(analiz.annexes))
        return analiz

    def questions(self) -> dict[str, dict]:
        """Analiz sonrası yanıt bekleyen sorular (yalnız None olmayanlar).

        Anahtarlar denetleyicideki `Q_*` sabitleridir: `foreign_references`, `delil_ek_dizisi`,
        `candidate_references`, `suggested_annexes`, `numbering`, `evidence_table`, `onceki_son_ek_no` (P1).
        """
        sorular: dict[str, dict] = {}
        for anahtar, uret in ((Q_FOREIGN, self.engine.foreign_question),
                              (Q_DELIL_EK, self.engine.delil_ek_question),
                              (Q_DEVAM, self.engine.devam_question),
                              (Q_CANDIDATE, self.engine.candidate_question),
                              (Q_SUGGEST, self.engine.suggestion_question),
                              (Q_NUMBERING, self.engine.numbering_question),
                              (Q_TABLE, self.engine.table_question)):
            soru = uret()
            if soru is not None:
                sorular[anahtar] = soru
        return sorular

    def decide(self, apply_fix: bool = False, add_table: bool = False,
               foreign_keys=None, accept_suggestions: bool = False,
               progress=None, cancel=None, delil_ek: Optional[str] = None) -> None:
        """Analiz kararlarını uygular (`EkleController.run_analysis` ile AYNI sıra).

        Sıra: şüpheli atıf yanıtı → "Delil N / Ek N" dizisi cevabı → önerilen eklerin kabulü → onay kararları.
        Yalnız ANALYZED aşamasında çağrılır; sonunda DECIDED'a geçer.
        """
        if self.stage != SessionStage.ANALYZED:
            raise ValueError("Analiz kararları yalnız dilekçe analizinden sonra verilir.")
        if foreign_keys is not None:
            # MCP/dış karar: tek cevap hem şüpheli hem aday atıf sorularını kapsar (boş liste = hepsi "hayır")
            self.engine.apply_foreign_answer(set(foreign_keys), adaylar_da=True)
        if delil_ek:
            self.engine.apply_delil_ek_answer(delil_ek)
        if accept_suggestions and self.engine.suggestion_question() is not None:
            self.engine.accept_suggestions()
        self.engine.apply_decisions(bool(apply_fix), bool(add_table), progress, cancel)
        self.stage = SessionStage.DECIDED
        log.info("Analiz kararları uygulandı: numara düzeltmesi=%s, tablo=%s", apply_fix, add_table)

    def renumber(self, apply: bool = True) -> None:
        """Numara düzeltmesini uygular/kaldırır; eşleştirmeden ÖNCE yapılmalı."""
        if self.stage != SessionStage.ANALYZED:
            raise ValueError("Numara düzeltmesi eşleştirmeden önce yapılır.")
        self.decide(apply_fix=bool(apply), add_table=bool(self.engine.add_table))

    def inject_table(self, value: bool = True) -> None:
        """Delil tablosu ekleme bayrağını ayarlar (ANALYZED ve sonrası)."""
        self._require(SessionStage.ANALYZED)
        self.engine.add_table = bool(value)

    # ------------------------------------------------- arayüz ince temsilcileri
    # Arayüz kendi soru akışını korur; bu temsilciler yalnız denetleyici çağrısını
    # iletir ve oturum aşamasını günceller (davranış değişmez, aynı argümanlar).
    def apply_foreign_answer(self, answer) -> None:
        """Şüpheli atıf cevabını denetleyiciye iletir; aşama en az ANALYZED olur."""
        self.engine.apply_foreign_answer(answer)
        self._yukselt(SessionStage.ANALYZED)

    def apply_atif_cevaplari(self, evet, hayir) -> None:
        """Şüpheli/aday atıf sorularına kısmi ya da tam cevap (MCP ``atif_cevapla``); yalnız ANALYZED aşamasında.
        Denetleyicinin ``apply_atif_cevaplari``sını çağırır (numara önerisi cevaplananlar düşülerek yeniden hesaplanır)."""
        if self.stage != SessionStage.ANALYZED:
            raise ValueError("Atıf soruları yalnız dilekçe analizinden sonra, kararlar verilmeden önce yanıtlanır.")
        self.engine.apply_atif_cevaplari(evet, hayir)

    def apply_candidate_answer(self, answer) -> None:
        """Aday atıf (K3 yakalama ağı) cevabını denetleyiciye iletir; aşama en az ANALYZED olur."""
        self.engine.apply_candidate_answer(answer)
        self._yukselt(SessionStage.ANALYZED)

    def apply_delil_ek_answer(self, answer) -> None:
        """"Delil N / Ek N" dizisi cevabını ("ayri" | "tek") denetleyiciye iletir; aşama en az ANALYZED olur."""
        self.engine.apply_delil_ek_answer(answer)
        self._yukselt(SessionStage.ANALYZED)

    def apply_devam_answer(self, answer) -> None:
        """P1/S25: "ekler EK-k'dan başlıyor, önceki dilekçenin devamı mı?" cevabını (True/"evet" | False/"hayir") denetleyiciye
        iletir; aşama en az ANALYZED olur."""
        self.engine.apply_devam_answer(answer)
        self._yukselt(SessionStage.ANALYZED)

    def set_onceki_son_ek_no(self, deger) -> dict:
        """P1/S25 dava ayarı: önceki dilekçenin son ek numarası (0 = yok). Eşleştirmeden ÖNCE (NEW..ANALYZED) dilekçe hemen
        yeniden değerlendirilir; sonraki aşamalarda ekler/eşleşmeler değişebileceğinden yalnız değer saklanır ve
        ``analiz_gerekli`` döner (yeniden analiz gerekir). Dönüş: {degisti, yeniden_analiz, analiz_gerekli, deger}."""
        self._arayuzden_devral()
        degisti = self.engine.set_onceki_son_ek_no(deger)
        yeniden = gerekli = False
        if degisti:
            if self.stage is SessionStage.ANALYZED and self.engine.original_analysis is not None:
                self.engine.yeniden_degerlendir()
                yeniden = True
            elif self.engine.original_analysis is not None and self.stage not in (SessionStage.NEW, SessionStage.OPENED):
                gerekli = True
        return {"degisti": degisti, "yeniden_analiz": yeniden, "analiz_gerekli": gerekli,
                "deger": self.engine.onceki_son_ek_no}

    def accept_suggestions(self) -> None:
        """Önerilen ekleri kabul eder; aşama en az ANALYZED olur."""
        self.engine.accept_suggestions()
        self._yukselt(SessionStage.ANALYZED)

    def apply_decisions(self, apply_fix: bool, add_table: bool,
                        progress=None, cancel=None) -> None:
        """Onay cevaplarını uygular; aşama en az DECIDED olur."""
        self.engine.apply_decisions(apply_fix, add_table, progress, cancel)
        self._yukselt(SessionStage.DECIDED)

    def index_and_match(self, progress=None, cancel=None) -> MatchingReport:
        """İndeksleme + eşleştirme (tek çağrı); aşama en az MATCHED olur."""
        rapor = self.engine.index_and_match(progress, cancel)
        self._yukselt(SessionStage.MATCHED)
        return rapor

    # ------------------------------------------------- indeksleme / eşleştirme
    def index(self, progress=None, cancel=None, percent=None) -> list[ClientDocument]:
        """Ek belgeleri okur ve böler (`EkleController._index_phase`); DECIDED ve sonrası.

        ``percent(adim, oran, ayrinti)`` verilirse indeksleme sırasında çağrılır (MCP tarama
        ilerlemesi için); verilmezse davranış değişmez. Önceki ``percent_cb`` geri konur.
        """
        self._require(SessionStage.DECIDED)
        onceki_cb = self.engine.percent_cb
        if percent is not None:
            self.engine.percent_cb = percent
        try:
            docs = self.engine._index_phase(progress, cancel)
        finally:
            if percent is not None:
                self.engine.percent_cb = onceki_cb
        self.stage = SessionStage.INDEXED
        log.info("Ek belgeler okundu: %d belge", len(docs))
        return docs

    def match(self, progress=None, cancel=None) -> MatchingReport:
        """Ekleri belgelerle eşleştirir (`EkleController._match_phase`); INDEXED ve sonrası."""
        self._require(SessionStage.INDEXED)
        rapor = self.engine._match_phase(progress, cancel)
        self.stage = SessionStage.MATCHED
        log.info("Eşleştirme tamamlandı: %d eşleşme", len(rapor.matches))
        return rapor

    def run_analysis(self, answer, progress=None, cancel=None) -> MatchingReport:
        """Tek çağrılık akış: analiz → kararlar → eşleştirme; OPENED ve sonrası (→ MATCHED)."""
        self._arayuzden_devral()
        self._require(SessionStage.OPENED)
        rapor = self.engine.run_analysis(answer, progress, cancel)
        self.stage = SessionStage.MATCHED
        log.info("Tek çağrılık akış tamamlandı: %d eşleşme", len(rapor.matches))
        return rapor

    # -------------------------------------------------------- çeviri / çıktı
    def translate(self, progress=None, cancel=None, translate_progress=None) -> None:
        """Yabancı dildeki belgeleri çevirir (`EkleController._translate_phase`); aşama değişmez."""
        self._require(SessionStage.MATCHED)
        self.engine._translate_phase(progress, cancel, translate_progress)

    def export(self, mode: Optional[ExportMode] = None, progress=None,
               cancel=None) -> ExportResult:
        """Ek dosyalarını dışa aktarır (`EkleController._export_phase`); MATCHED ve sonrası → EXPORTED."""
        self._require(SessionStage.MATCHED)
        sonuc = self.engine._export_phase(mode, progress, cancel)
        self.stage = SessionStage.EXPORTED
        log.info("Dışa aktarma tamamlandı: %d sayfa", sonuc.total_pages)
        return sonuc

    def translate_and_export(self, mode: Optional[ExportMode] = None, progress=None,
                             cancel=None, translate_progress=None) -> ExportResult:
        """Çeviri + dışa aktarma tek çağrıda (`EkleController.translate_and_export`) → EXPORTED."""
        sonuc = self.engine.translate_and_export(mode, progress, cancel, translate_progress)
        self.stage = SessionStage.EXPORTED
        log.info("Çeviri + dışa aktarma tamamlandı: %d sayfa", sonuc.total_pages)
        return sonuc

    # ------------------------------------------------- eşleşme düzeltmeleri
    def _matched_edit(self) -> None:
        """Eşleşme düzeltmeleri MATCHED/EXPORTED ister; EXPORTED ise MATCHED'e iner.

        Düzeltmeden sonra çıktı yeniden üretilmelidir; bu yüzden aşama geri alınır.
        """
        self._require(SessionStage.MATCHED)
        # D5/KUSUR-9: aşama MATCHED görünse bile eşleşme verisi yoksa düzenleme yapılamaz;
        # aksi hâlde `assign` gibi yöntemler `AttributeError` ile çökerdi.
        if self.engine.matching is None:
            raise ValueError(
                "Eşleştirme verisi bulunamadı; ekleri önce 'Tara ve Eşleştir' ile eşleştirin.")
        if self.stage == SessionStage.EXPORTED:
            self.stage = SessionStage.MATCHED

    def _match(self, match_id: str) -> MatchResult:
        """Kimliğe göre eşleşme; yoksa Türkçe ValueError (denetleyici sessizce geçmesin)."""
        m = self.engine.match_by_id(match_id)
        if m is None:
            raise ValueError(f"Eşleşme bulunamadı: {match_id}")
        return m

    def confirm(self, match_id: str) -> MatchResult:
        """Eşleşmeyi kullanıcı tarafından onaylandı olarak işaretler."""
        self._matched_edit()
        m = self._match(match_id)
        self.engine.set_status(match_id, MatchStatus.USER_CONFIRMED)
        log.info("Eşleşme onaylandı: EK-%d", m.annex_number)
        return m

    def unassign(self, match_id: str) -> MatchResult:
        """Eşleşmeyi kaldırır (reddedildi), eki yeniden numaralar, belgeyi çekmeceye döndürür."""
        self._matched_edit()
        m = self._match(match_id)
        self.engine.set_status(match_id, MatchStatus.USER_REJECTED)
        self.engine._renumber(m.annex_number)
        self.engine._refresh_unmatched(m.document_id)
        log.info("Eşleşme kaldırıldı: EK-%d, belge=%s", m.annex_number, m.document_id)
        return m

    def unassign_many(self, match_ids: list[str]) -> list[MatchResult]:
        """Birden çok eşleşmeyi ATOMİK olarak kaldırır (SIRA3H H4 / 3.B(d), ters yön).

        `match_ids`: eşleşme kimlikleri (ağaçtaki belge satırlarından çekmeceye sürüklenenler).
        Belgeler "açıkta kalan"a döner. Hepsi ya çıkarılır ya da hiçbiri: bir kimlik bulunamazsa
        hiçbir yazma yapılmaz, Türkçe `ValueError` yükselir. Başarıda TEK geri alma adımı oluşur
        (`undo` hepsini birden geri koyar). Tek öğede de aynı yol izlenir; böylece tekli
        sürükleme de geri alınabilir. Davranış tek öğede `unassign` ile aynıdır (tek fark:
        geri alma adımı da oluşur).
        """
        self._matched_edit()
        kimlikler: list[str] = []
        for mid in (match_ids or []):
            mid = str(mid)
            if mid and mid not in kimlikler:      # yinelenen kimlik iki kez çıkarılmasın
                kimlikler.append(mid)
        if not kimlikler:
            raise ValueError("Çıkarılacak belge seçilmedi.")
        ekler = sorted({self._match(mid).annex_number for mid in kimlikler})
        if len(kimlikler) == 1:
            etiket = f"EK-{ekler[0]}'den belge çıkarıldı"
        elif len(ekler) == 1:
            etiket = f"{len(kimlikler)} belge EK-{ekler[0]}'den çıkarıldı"
        else:
            etiket = f"{len(kimlikler)} belge eklerden çıkarıldı"
        asama = self.stage
        # SIRA3I I2: ağaçtan çekmeceye bırakma ÇEKMECE bölgesini etkiler; tek "Geri Al"
        # düğmesi bu adımdan sonra çekmece başlığında görünür.
        snap = self.engine._snapshot(etiket, bolge="cekmece")
        taban = len(self.engine._undo_stack)
        sonuc: list[MatchResult] = []
        try:
            for mid in kimlikler:
                sonuc.append(self.unassign(mid))   # mantık kopyalanmaz, tekli yol kullanılır
        except ValueError as exc:                  # atomik: hiçbiri çıkarılmamış olsun
            del self.engine._undo_stack[taban:]
            self._geri_yukle(snap)
            self.stage = asama
            log.warning("Toplu çıkarma geri alındı: %s", exc)
            raise ValueError(
                f"Belgeler ekten çıkarılamadı, hiçbiri çıkarılmadı: {exc}") from exc
        del self.engine._undo_stack[taban:]        # belge başına adımlar → tek adım
        self.engine._undo_stack.append(snap)
        log.info("%d belge ekten çıkarıldı (tek geri alma adımı)", len(sonuc))
        return sonuc

    def assign(self, annex_number: int, document_id: str, segment_id: Optional[str] = None,
               page_range: Optional[tuple[int, int]] = None) -> MatchResult:
        """Açıkta kalan bir belgeyi/parçayı doğrudan bir eke ekler (YENİ eşleşme üretir).

        `page_range`: 1 tabanlı, kapsayıcı; verilirse dosyada o aralık için sanal bir parça
        (`EkleController._make_custom_segment`) üretilir. İşlem geri alınabilir (`undo`).
        """
        self._matched_edit()
        n = int(annex_number)
        ekler = {a.annex_number for a in (self.engine.analysis.annexes if self.engine.analysis else [])}
        if n not in ekler:
            raise ValueError(f"EK-{n} dilekçede bulunamadı.")
        d = self.engine.doc_by_id(document_id)
        if d is None:
            raise ValueError(f"Belge bulunamadı: {document_id}")
        if self.engine.is_container(d):
            raise ValueError("Bu bir kapsayıcı dosya; içindeki belgelerden birini seçin.")
        if segment_id is not None and not any(s.id == segment_id for s in d.segments):
            raise ValueError("Seçilen parça bu dosyada yok.")
        if page_range is not None:
            a, b = page_range
            if not (1 <= a <= b <= max(d.page_count, 1)):
                raise ValueError(f"Sayfa aralığı geçersiz: {a}–{b} (dosya {max(d.page_count, 1)} sayfa).")
        bagli = self.engine._linked_matches(document_id, segment_id)
        if bagli:
            raise ValueError(f"Bu belge EK-{bagli[0].annex_number}'de; önce oradan çıkarın.")

        snap = self.engine._snapshot(f"EK-{n}'e belge eklendi")
        if page_range is not None:
            a, b = page_range
            seg = self.engine._make_custom_segment(d, a - 1, b - 1)
            d.segments.append(seg)
            self.engine._custom_segments.add(seg.id)
            segment_id = seg.id

        ayni_ekte = [x.order_in_annex for x in self.engine.matching.matches if x.annex_number == n]
        m = MatchResult(
            annex_number=n, document_id=document_id, segment_id=segment_id, confidence=100.0,
            rationale="Kullanıcı tarafından eklendi", status=MatchStatus.MANUAL,
            evidence=[MatchEvidence(field="kullanıcı", value="Elle seçim", weight=100.0)],
            order_in_annex=max(ayni_ekte, default=0) + 1,
        )
        m.translate = (self.engine.is_foreign(m) and self.engine.translate_enabled
                       and features.yerel_ceviri_etkin())
        self.engine.matching.matches.append(m)
        self.engine._renumber(n)
        self.engine._refresh_unmatched(document_id)
        self.engine._invalidate_label_cache([document_id])
        self.engine._undo_stack.append(snap)
        log.info("Belge EK-%d'ye eklendi: %s", n, d.original_name)
        return m

    def assign_suggested(self, fill, ek_bos_olmali: bool = True) -> Optional[MatchResult]:
        """Arka plan yapay zekâ önerisini (``matcher.LLMFill``) boş bir eke ekler; koşullar bozulduysa None.

        Kullanıcı bu arada ekle ilgilendiyse öneri SESSİZCE atlanır: aşama MATCHED değilse (dışa aktarma sürüyor/bitti),
        ek artık boş değilse (kullanıcı kendisi doldurdu), belge/sayfalar başka bir eke bağlandıysa. Eşleşme
        `MatchStatus.AUTO` ve en çok "Kontrol edin" güveniyle yazılır; her öneri kendi geri alma adımını oluşturur.
        ``ek_bos_olmali=False`` yalnız AYNI öneri grubunun ikinci ve sonraki belgeleri içindir (ilki eklendiyse).
        """
        e = self.engine
        if self.stage != SessionStage.MATCHED or e.matching is None or e.analysis is None:
            return None
        n = int(fill.annex_number)
        if n not in {a.annex_number for a in e.analysis.annexes}:
            return None
        if ek_bos_olmali and any(x.annex_number == n and x.status != MatchStatus.USER_REJECTED
                                 for x in e.matching.matches):
            return None   # ek, öneri gelmeden dolmuş: kullanıcının seçimi korunur (aynı ekin 2. belgesi: False)
        d = e.doc_by_id(fill.document_id)
        if d is None or e.is_container(d) or not (0 <= fill.page_start <= fill.page_end < max(d.page_count, 1)):
            return None
        seg = next((s for s in d.segments
                    if s.page_start == fill.page_start and s.page_end == fill.page_end), None)
        if e._overlaps("", d.id, fill.page_start + 1, fill.page_end + 1) \
                or e._linked_matches(d.id, seg.id if seg else None):
            return None
        snap = e._snapshot(f"EK-{n}: yapay zekâ önerisi eklendi")
        if seg is None:
            seg = e._make_custom_segment(d, fill.page_start, fill.page_end)
            d.segments.append(seg)
            e._custom_segments.add(seg.id)
        ayni_ekte = [x.order_in_annex for x in e.matching.matches if x.annex_number == n]
        m = MatchResult(
            annex_number=n, document_id=d.id, segment_id=seg.id, confidence=min(float(fill.confidence), 74.0),
            rationale=fill.rationale, status=MatchStatus.AUTO, evidence=list(fill.evidence),
            order_in_annex=max(ayni_ekte, default=0) + 1)
        m.translate = (e.is_foreign(m) and e.translate_enabled and features.yerel_ceviri_etkin())
        e.matching.matches.append(m)
        e._renumber(n)
        e._refresh_unmatched(d.id)
        e._invalidate_label_cache([d.id])
        e._undo_stack.append(snap)
        log.info("Yapay zekâ önerisi EK-%d'ye eklendi: %s", n, d.original_name)
        return m

    def _geri_yukle(self, snap: dict) -> None:
        """Motorun anlık görüntüsünü geri yükler (`undo_last_replace` ile aynı alanlar).

        Toplu ekleme atomik olsun diye kullanılır: hata hâlinde yarım yazmalar silinir.
        """
        e = self.engine
        e.matching.matches = snap["matches"]
        e.matching.unmatched_documents = snap["unmatched"]
        for d in e.documents:
            if d.id in snap["segments"]:
                d.segments = list(snap["segments"][d.id])
        e._custom_segments = set(snap["custom"])
        e._remainder_segments = set(snap["remainder"])

    def assign_many(self, annex_number: int,
                    ogeler: list[tuple[str, Optional[str]]]) -> list[MatchResult]:
        """Birden çok açıkta kalan belgeyi AYNI eke atomik olarak ekler (SIRA3E 3.7b).

        `ogeler`: ``(document_id, segment_id | None)`` çiftleri; çekmecedeki görünüm sırasıyla.
        Belgeler verilen sırayla eklenir (`order_in_annex` sırayla artar). Hepsi ya eklenir ya
        da hiçbiri: bir belgede hata olursa anlık görüntü geri yüklenir, yarım geri alma adımları
        atılır ve Türkçe `ValueError` yükselir. Başarıda TEK geri alma adımı oluşur (`undo`
        hepsini birden geri alır). Tek öğe için doğrudan `assign` yolu kullanılır.
        """
        self._matched_edit()
        n = int(annex_number)
        ogeler = list(ogeler or [])
        if not ogeler:
            raise ValueError("Eklenecek belge seçilmedi.")
        if len(ogeler) == 1:                       # tekli sürükleme: davranış değişmesin
            return [self.assign(n, ogeler[0][0], ogeler[0][1])]
        asama = self.stage
        snap = self.engine._snapshot(f"EK-{n}'e {len(ogeler)} belge eklendi")
        taban = len(self.engine._undo_stack)
        sonuc: list[MatchResult] = []
        try:
            for doc_id, seg_id in ogeler:
                sonuc.append(self.assign(n, doc_id, seg_id))
        except ValueError as exc:                  # atomik: hiçbiri eklenmemiş olsun
            del self.engine._undo_stack[taban:]    # belge başına oluşan yarım adımlar
            self._geri_yukle(snap)
            self.stage = asama
            log.warning("Toplu ekleme geri alındı (EK-%d): %s", n, exc)
            raise ValueError(
                f"Belgeler EK-{n}'e eklenemedi, hiçbiri eklenmedi: {exc}") from exc
        del self.engine._undo_stack[taban:]        # belge başına adımlar → tek adım
        self.engine._undo_stack.append(snap)
        log.info("%d belge EK-%d'ye eklendi (tek geri alma adımı)", len(sonuc), n)
        return sonuc

    def move(self, match_id: str, to_annex: int, position: Optional[int] = None) -> MatchResult:
        """Eşleşmeyi başka eke taşır ya da aynı ek içinde yeniden sıralar (position: 0 tabanlı).

        KUSUR-30 (SIRA3I I1): taşıma da `assign`/`assign_many`/`unassign_many` gibi KENDİ geri
        alma adımını yazar. Böylece yığında eski bir işlem varken Geri Al, taşımayı değil o eski
        işlemi geri almaz. `move_many` belge başına oluşan bu adımları silip yerine TEK adım
        koyar (davranış değişmez).
        """
        self._matched_edit()
        m = self._match(match_id)
        hedef = int(to_annex)
        etiket = (f"EK-{m.annex_number}'de belge sırası değişti" if hedef == m.annex_number
                  else f"EK-{m.annex_number}'deki belge EK-{hedef}'e taşındı")
        snap = self.engine._snapshot(etiket)
        self.engine.move_match(match_id, hedef, position)
        self.engine._undo_stack.append(snap)      # tek geri alma adımı
        log.info("Eşleşme taşındı: EK-%d (geri alma adımı yazıldı)", m.annex_number)
        return m

    def move_many(self, match_ids: list[str], to_annex: int,
                  position: Optional[int] = None) -> list[MatchResult]:
        """Birden çok eşleşmeyi ATOMİK olarak başka eke taşır (SIRA3H H6 / 3.B(f)).

        `match_ids`: ağaçta çoklu seçilmiş belge (eşleşme) kimlikleri; ağaç sırasıyla verilir.
        Hepsi ya taşınır ya hiçbiri: bir kimlik bulunamazsa hiçbir yazma yapılmaz ve Türkçe
        `ValueError` yükselir. `position` verilirse seçilenler hedef ekin o sırasından itibaren
        (kendi aralarındaki sırayı koruyarak) yerleştirilir. Başarıda TEK geri alma adımı oluşur.
        Tek öğede de aynı yol izlenir; böylece tekli sürükleme ile davranış ayrışmaz.
        """
        self._matched_edit()
        kimlikler: list[str] = []
        for mid in (match_ids or []):
            mid = str(mid)
            if mid and mid not in kimlikler:      # yinelenen kimlik iki kez taşınmasın
                kimlikler.append(mid)
        if not kimlikler:
            raise ValueError("Taşınacak belge seçilmedi.")
        ekler = sorted({self._match(mid).annex_number for mid in kimlikler})
        if len(kimlikler) == 1:
            etiket = f"EK-{ekler[0]}'deki belge taşındı"
        else:
            etiket = f"{len(kimlikler)} belge EK-{int(to_annex)}'e taşındı"
        asama = self.stage
        snap = self.engine._snapshot(etiket)
        taban = len(self.engine._undo_stack)
        sonuc: list[MatchResult] = []
        try:
            for i, mid in enumerate(kimlikler):
                # Hedef sıra verildiyse seçilenler kendi sırasını korusun diye birer birer kaydır.
                hedef_sira = None if position is None else int(position) + i
                sonuc.append(self.move(mid, int(to_annex), hedef_sira))
        except ValueError as exc:                  # atomik: hiçbiri taşınmamış olsun
            del self.engine._undo_stack[taban:]
            self._geri_yukle(snap)
            self.stage = asama
            log.warning("Toplu taşıma geri alındı: %s", exc)
            raise ValueError(
                f"Belgeler taşınamadı, hiçbiri taşınmadı: {exc}") from exc
        del self.engine._undo_stack[taban:]        # belge başına adımlar → tek adım
        self.engine._undo_stack.append(snap)
        log.info("%d belge EK-%s'e taşındı (tek geri alma adımı)", len(sonuc), to_annex)
        return sonuc

    def replace(self, match_id: str, document_id: str, segment_id: Optional[str] = None,
                page_range: Optional[tuple[int, int]] = None) -> MatchResult:
        """Eşleşmedeki belgeyi aynı ekte başka bir belge/parça/sayfa aralığıyla değiştirir."""
        self._matched_edit()
        self._match(match_id)
        return self.engine.replace_match(match_id, document_id, segment_id, page_range)

    def rename_document(self, document_id: str, name: str) -> ClientDocument:
        """Belgenin görünen adını değiştirir (MATCHED ve sonrası); geri alınabilir.

        Uydurma koruması: `document_id` YALNIZ oturumdaki mevcut belge kimliklerinden biri
        olabilir; bulunamazsa Türkçe `ValueError` yükselir. Ad değişikliği denetleyicinin geri
        alma yığınına ``belge_adlari`` anahtarıyla yazılır; `undo` adı da eski hâline döndürür
        (`undo_last_replace` bilinmeyen anahtarları yok sayar).
        """
        self._matched_edit()
        belge = self.engine.doc_by_id(str(document_id))
        if belge is None:
            raise ValueError(f"Belge bulunamadı: {document_id}")
        yeni_ad = (name or "").strip()
        if not yeni_ad:
            raise ValueError("Belge adı boş olamaz.")
        if yeni_ad == belge.original_name:
            return belge                       # değişiklik yok: boş geri alma adımı yazılmaz
        eski_ad = belge.original_name
        snap = self.engine._snapshot(f"'{eski_ad}' adı değiştirildi")
        snap["belge_adlari"] = {belge.id: eski_ad}
        belge.original_name = yeni_ad
        gunluk_maske.belge_adi_kaydet(eski_ad)
        gunluk_maske.belge_adi_kaydet(yeni_ad)
        self.engine._invalidate_label_cache([belge.id])
        self.engine._undo_stack.append(snap)   # tek geri alma adımı
        log.info("Belge adı değiştirildi: %s → %s", eski_ad, yeni_ad)
        return belge

    def undo(self) -> Optional[str]:
        """Son 'Yerine Belge Seç' işlemini geri alır; geri alınan işlemin etiketini döner."""
        self._matched_edit()
        son_adim = self.engine._undo_stack[-1] if self.engine._undo_stack else None
        etiket = self.engine.undo_last_replace()
        # Ad değişikliği adımları adı da geri yükler (denetleyici yığınındaki "belge_adlari").
        if etiket and son_adim is not None and son_adim.get("belge_adlari"):
            for belge_id, eski_ad in son_adim["belge_adlari"].items():
                belge = self.engine.doc_by_id(belge_id)
                if belge is not None:
                    belge.original_name = eski_ad
            self.engine._invalidate_label_cache(list(son_adim["belge_adlari"]))
        if etiket and son_adim is not None:
            for idx in son_adim.get("dis_karar_idx", ()):
                if 0 <= idx < len(self.decision_log):
                    self.decision_log[idx].geri_alindi = True
        if etiket:
            log.info("Geri alındı: %s", etiket)
        return etiket

    def add_annex(self, document_id: str, segment_id: Optional[str] = None, title: str = "",
                  subject: str = "") -> PetitionAnnex:
        """Açıkta kalan belgeyi yeni ek olarak ekler (`EkleController.add_unmatched_as_annex`)."""
        self._matched_edit()
        acikta = self.engine.matching.unmatched_documents if self.engine.matching else []
        uygun = next((u for u in acikta
                      if u.document_id == document_id and u.segment_id == segment_id), None)
        if uygun is None:
            raise ValueError("Bu belge açıkta kalan belgeler arasında bulunamadı.")
        annex = self.engine.add_unmatched_as_annex(uygun, title, subject)
        log.info("Açıkta kalan belge yeni ek yapıldı: EK-%d", annex.annex_number)
        return annex

    def set_translate(self, match_id: str, value: bool = True) -> MatchResult:
        """Tek eşleşmenin 'Çeviri Yap' kutusunu değiştirir."""
        self._matched_edit()
        m = self._match(match_id)
        if value and not self.engine.ceviri_izinli(m):
            raise ValueError(features.YEREL_CEVIRI_YOK_IPUCU)
        self.engine.set_translate(match_id, bool(value))
        return m

    def set_client_translation(self, match_ids: list[str], metin: str) -> TranslationResult:
        """İstemci (MCP) üretimi Türkçe çeviriyi verilen eşleşmelere çeviri olarak bağlar.

        Çıktı yeniden üretilmelidir: EXPORTED ise MATCHED'e iner. Geri alma yığınına YAZILMAZ
        (çeviri, aynı belge için yeniden verilerek değiştirilir)."""
        self._matched_edit()
        hedefler = [self._match(i) for i in match_ids]
        return self.engine.istemci_cevirisi_ekle(hedefler, metin)

    def clear_client_translation(self, match_ids: list[str]) -> list[str]:
        """İstemci (MCP) çevirisini verilen eşleşmelerden kaldırır; kaldırılan kimlikleri döndürür.

        `set_client_translation` ile simetrik ince temsilci: mantık kopyalanmaz, denetleyiciye
        devredilir. Yalnız ``model="istemci"`` çeviriler silinir; yerel/başka çeviriye dokunulmaz.
        Çıktı yeniden üretilmelidir: EXPORTED ise MATCHED'e iner (geri alma yığınına yazılmaz)."""
        self._matched_edit()
        hedefler = [self._match(i) for i in match_ids]
        kaldirilan = self.engine.istemci_cevirisi_sil(hedefler)
        if kaldirilan:
            log.info("İstemci çevirisi geri alındı: %d eşleşme", len(kaldirilan))
        return kaldirilan

    def set_translate_all(self, value: bool = True) -> None:
        """Tüm yabancı belgelerin çeviri işaretini birlikte değiştirir.

        Arayüz bu kutuyu ANALİZDEN ÖNCE de kapatabilir (U4a): eşleştirme henüz yokken
        yalnız `translate_enabled` ayarı değişir, aşama ön koşulu aranmaz. Eşleştirme
        varsa MATCHED/EXPORTED gerekir (E7 kuralı) ve EXPORTED ise MATCHED'e inilir.
        """
        if self.engine.matching is None:
            self.engine.set_translate_all(bool(value))
            return
        self._matched_edit()
        self.engine.set_translate_all(bool(value))

    # ---------------------------------------------- arayüz için ince temsilciler
    def set_status(self, match_id: str, status: MatchStatus) -> None:
        """Arayüz için ince temsilci (U4a): eşleşme durumunu denetleyiciye iletir.

        Varsayılan durum değişikliği kullanıcı onayı/reddi olduğundan çıktı yeniden
        üretilebilir; aşama burada geri alınmaz (E7'deki `confirm`/`unassign` farklıdır).
        """
        self.engine.set_status(match_id, status)

    def add_unmatched_as_annex(self, u, title: str, subject: str = "") -> PetitionAnnex:
        """Arayüz için ince temsilci (U4a): açıkta kalan belgeyi yeni ek yapar.

        `u` bir `UnmatchedDocument`'tır; mantık kopyalanmaz, denetleyiciye devredilir.
        """
        self._matched_edit()
        snap = self.engine._snapshot("Yeni ek oluşturuldu")
        snap["annexes"] = list(self.engine.analysis.annexes)
        snap["added"] = list(self.engine.added_annex_numbers)
        annex = self.engine.add_unmatched_as_annex(u, title, subject)
        self.engine._undo_stack.append(snap)
        log.info("Açıkta kalan belge yeni ek yapıldı: EK-%d", annex.annex_number)
        return annex

    # ---------------------------------------------------------------- dış kararlar
    def apply_external_decisions(self, decisions, dry_run: bool = False) -> list[DecisionOutcome]:
        """Dış istemciden (MCP) gelen toplu kararları ATOMİK olarak uygular.

        Kararlardan biri hata verirse oturum kararlar öncesi duruma döndürülür ve tüm
        sonuçlar `ok=False` bildirilir (hatalı olanın mesajı gerçek nedeni taşır).
        `dry_run=True` ise kararlar kopya bir oturumda denenir; asıl durum değişmez,
        denetim izine (``decision_log``) de yazılmaz.
        """
        kararlar = list(decisions)
        if not kararlar:
            return []
        eslesme = [k for k in kararlar if k.kind in _ESLESME_TURLERI]
        dilekce = [k for k in kararlar if k.kind in _DILEKCE_TURLERI]
        if eslesme and dilekce:
            mesaj = "Dilekçe kararları ile eşleşme kararları ayrı gönderilmeli."
            return [DecisionOutcome(index=i, kind=k.kind, ok=False, message=mesaj)
                    for i, k in enumerate(kararlar)]
        if dilekce:
            return self._dilekce_kararlari(kararlar, dry_run)

        hedef = self
        if dry_run:
            # Kopya oturum: aynı durum yeni denetleyiciye yazılır, asıl nesneye dokunulmaz.
            hedef = CaseSession()
            hedef.restore_state(self.to_state())
        snap = hedef.to_state()  # geri alma anlık görüntüsü (kararlar öncesi)
        # D5/KUSUR-4: `restore_state` denetleyicinin geri alma yığınını boşaltır (reset). Toplu
        # karar geri alındığında kullanıcının "Yerine Belge Seç" geçmişi kaybolmamalı; yığın
        # yedeklenir ve başarısızlıkta geri konur (`can_undo` değişmez).
        yedek_yigin = list(hedef.engine._undo_stack)
        try:
            hedef._matched_edit()  # MATCHED/EXPORTED ister; EXPORTED ise MATCHED'e iner
        except ValueError as exc:
            # D5/KUSUR-9: yanlış aşamada eşleşme kararı istisna fırlatmaz; dilekçe kararlarıyla
            # aynı davranış — karar başına `ok=False` ve açıklayıcı ileti döner.
            log.warning("Dış kararlar uygulanamadı (aşama): %s", gizli_hata(exc))
            return [DecisionOutcome(index=i, kind=k.kind, ok=False, message=str(exc))
                    for i, k in enumerate(kararlar)]

        sonuclar: list[DecisionOutcome] = []
        log_taban = len(hedef.decision_log)
        for i, karar in enumerate(kararlar):
            yigin_taban = len(hedef.engine._undo_stack)
            try:
                match_id, ek_no, mesaj = hedef._disa_karar_uygula(karar)
                # Bu kararın ürettiği geri alma adımlarına decision_log dizinini yaz;
                # `undo` o adımı geri alırken ilgili kaydı geri_alindi=True işaretler.
                for adim in hedef.engine._undo_stack[yigin_taban:]:
                    adim.setdefault("dis_karar_idx", []).append(log_taban + i)
            except Exception as exc:  # noqa: BLE001 — hangi kararın sorun çıkardığı bildirilir
                hedef.restore_state(snap)
                # D5/KUSUR-4: geri alma yığını kararlar öncesi hâline döner.
                hedef.engine._undo_stack[:] = yedek_yigin
                log.warning("Dış karar uygulanamadı (%d, %s): %s", i, karar.kind.value, gizli_hata(exc))
                return [
                    DecisionOutcome(index=j, kind=k.kind, ok=False,
                                    message=str(exc) if j == i else "Toplu karar geri alındı.")
                    for j, k in enumerate(kararlar)
                ]
            sonuclar.append(DecisionOutcome(index=i, kind=karar.kind, ok=True, message=mesaj,
                                            match_id=match_id, annex_number=ek_no))

        if not dry_run:
            self.decision_log.extend(k.model_copy(deep=True) for k in kararlar)
        log.info("Dış kararlar uygulandı: %d karar (dry_run=%s)", len(kararlar), dry_run)
        return sonuclar

    def _disa_karar_uygula(self, karar: ExternalDecision) -> tuple[Optional[str], Optional[int], str]:
        """Tek eşleşme kararını uygular; ``(match_id, ek no, mesaj)`` döner."""
        tur = karar.kind
        if tur is ExternalDecisionKind.ASSIGN:
            if karar.annex_number is None:
                raise ValueError("Ek numarası olmadan belge eklenemez.")
            if not karar.document_id:
                raise ValueError("Belge kimliği olmadan belge eklenemez.")
            m = self.assign(int(karar.annex_number), karar.document_id, karar.segment_id,
                            karar.page_range)
            self._disa_karar_izi(m, karar)
            return m.id, m.annex_number, f"Belge EK-{m.annex_number}'e eklendi."
        if tur is ExternalDecisionKind.UNASSIGN:
            m = self.unassign(self._karar_match_id(karar))
            return m.id, m.annex_number, f"Eşleşme kaldırıldı (EK-{m.annex_number})."
        if tur is ExternalDecisionKind.REPLACE:
            if not karar.document_id:
                raise ValueError("Belge kimliği olmadan belge değiştirilemez.")
            m = self.replace(self._karar_match_id(karar), karar.document_id, karar.segment_id,
                             karar.page_range)
            self._disa_karar_izi(m, karar)
            return m.id, m.annex_number, f"EK-{m.annex_number}'teki belge değiştirildi."
        if tur is ExternalDecisionKind.ADD_ANNEX:
            if not karar.document_id:
                raise ValueError("Belge kimliği olmadan ek eklenemez.")
            annex = self.add_annex(karar.document_id, karar.segment_id, karar.title, karar.subject)
            return None, annex.annex_number, f"Yeni ek eklendi: EK-{annex.annex_number}"
        if tur is ExternalDecisionKind.SET_TRANSLATE:
            ceviri = bool(karar.value)
            m = self.set_translate(self._karar_match_id(karar), ceviri)
            return m.id, m.annex_number, (
                "Çeviri işaretlendi." if ceviri else "Çeviri işareti kaldırıldı.")
        raise ValueError(f"Bu karar türü eşleşme kararı değil: {tur.value}")

    @staticmethod
    def _karar_match_id(karar: ExternalDecision) -> str:
        """Kararın eşleşme kimliği; boşsa Türkçe ValueError."""
        if not karar.match_id:
            raise ValueError(f"{karar.kind.value} kararı için eşleşme kimliği gerekli.")
        return karar.match_id

    @staticmethod
    def _disa_karar_izi(m: MatchResult, karar: ExternalDecision) -> None:
        """assign/replace sonucunu dış kararın güven/gerekçe/kaynak bilgisiyle damgalar."""
        m.status = MatchStatus.AUTO
        m.confidence = float(karar.confidence)
        m.rationale = karar.rationale
        m.evidence = [MatchEvidence(field="dış karar", value=f"yapay zekâ (dış): {karar.source}",
                                    weight=float(karar.confidence))]

    def _dilekce_kararlari(self, kararlar: list[ExternalDecision],
                           dry_run: bool = False) -> list[DecisionOutcome]:
        """Dilekçe türü kararları TEK `decide` çağrısına çevirip uygular (E13).

        Aynı tür iki kez gönderilemez (hangi değerin geçerli olduğu belirsiz olur);
        hata durumunda oturum kararlar öncesine döner (E12 ile aynı atomiklik).
        """
        turler = [k.kind for k in kararlar]
        tekrar = next((t for t in turler if turler.count(t) > 1), None)
        if tekrar is not None:
            mesaj = f"Aynı karar türü birden çok kez gönderilemez: {tekrar.value}"
            return [DecisionOutcome(index=i, kind=k.kind, ok=False, message=mesaj)
                    for i, k in enumerate(kararlar)]
        if self.stage != SessionStage.ANALYZED:
            mesaj = "Dilekçe kararları yalnız dilekçe analiz edildikten sonra, eşleştirmeden önce verilir."
            return [DecisionOutcome(index=i, kind=k.kind, ok=False, message=mesaj)
                    for i, k in enumerate(kararlar)]

        hedef = self
        if dry_run:
            # Kopya oturum: asıl nesneye (ve denetim izine) dokunulmaz.
            hedef = CaseSession()
            hedef.restore_state(self.to_state())
        snap = hedef.to_state()  # geri alma anlık görüntüsü (kararlar öncesi)
        try:
            sonuclar = hedef._dilekce_decide(kararlar)
        except Exception as exc:  # noqa: BLE001 — neden tüm kararlara yazılır
            hedef.restore_state(snap)
            log.warning("Dilekçe kararları uygulanamadı: %s", gizli_hata(exc))
            return [DecisionOutcome(index=i, kind=k.kind, ok=False, message=str(exc))
                    for i, k in enumerate(kararlar)]

        if not dry_run:
            self.decision_log.extend(k.model_copy(deep=True) for k in kararlar)
        log.info("Dilekçe kararları uygulandı: %d karar (dry_run=%s)", len(kararlar), dry_run)
        return sonuclar

    def _dilekce_decide(self, kararlar: list[ExternalDecision]) -> list[DecisionOutcome]:
        """Kararları tek `decide(...)` çağrısına indirger; karar başına sonuç üretir."""
        apply_fix = False
        add_table = False
        kabul = False
        foreign_keys: Optional[list[tuple[int, int]]] = None
        delil_ek: Optional[str] = None
        for karar in kararlar:
            if karar.kind is ExternalDecisionKind.APPLY_NUMBERING_FIX:
                apply_fix = bool(karar.value)
            elif karar.kind is ExternalDecisionKind.ADD_TABLE:
                add_table = bool(karar.value)
            elif karar.kind is ExternalDecisionKind.FOREIGN_ANSWER:
                foreign_keys = [(int(a), int(b)) for a, b in karar.foreign_keys]
            elif karar.kind is ExternalDecisionKind.ACCEPT_SUGGESTIONS:
                kabul = bool(karar.value)
            elif karar.kind is ExternalDecisionKind.DELIL_EK_ANSWER:
                if karar.delil_ek not in DELIL_EK_CEVAPLARI:
                    raise ValueError("delil_ek_answer kararı için delil_ek 'ayri' ya da 'tek' olmalı.")
                delil_ek = karar.delil_ek
        self.decide(apply_fix=apply_fix, add_table=add_table,
                    foreign_keys=foreign_keys, accept_suggestions=kabul, delil_ek=delil_ek)
        return [DecisionOutcome(index=i, kind=k.kind, ok=True, message=_dilekce_mesaji(k))
                for i, k in enumerate(kararlar)]

    # -------------------------------------------------------------------- durum
    def to_state(self) -> CaseSessionState:
        """Oturumun kaydedilebilir anlık görüntüsünü üretir (tümü derin kopya)."""
        e = self.engine
        return CaseSessionState(
            app_version=APP_VERSION,
            stage=self.stage,
            petition_path=e.petition,
            client_folder=e.client_folder,
            output_dir=e.output_dir,
            use_llm=e.use_llm,
            ocr=e.ocr,
            threshold=e.threshold,
            translate_enabled=e.translate_enabled,
            export_mode=e.export_mode,
            original_analysis=_kopya(e.original_analysis),
            analysis=_kopya(e.analysis),
            base_petition=e.base_petition,
            current_petition=e.current_petition,
            apply_fix=e.apply_fix,
            add_table=e.add_table,
            added_annex_numbers=list(e.added_annex_numbers),
            include_foreign=sorted(e.include_foreign),
            cevaplanan_atiflar=sorted(e.cevaplanan_atiflar),
            delil_ek_cevabi=e.delil_modu,
            onceki_son_ek_no=e.onceki_son_ek_no,
            devam_cevabi=e.devam_cevabi,
            documents=[d.model_copy(deep=True) for d in e.documents],
            matching=_kopya(e.matching),
            translations={k: v.model_copy(deep=True) for k, v in e.translations.items()},
            custom_segment_ids=sorted(e._custom_segments),
            remainder_segment_ids=sorted(e._remainder_segments),
            unsupported_files=list(e.unsupported_files),
            decision_log=[k.model_copy(deep=True) for k in self.decision_log],
        )

    def restore_state(self, state: CaseSessionState) -> None:
        """Durumu VAR OLAN denetleyiciye YERİNDE yazar.

        Yeni `EkleController` KURULMAZ: arayüz bileşenleri aynı nesneyi tutmaya devam eder.
        """
        e = self.engine
        # Önce denetleyicinin kendi temizliği (geri alma yığını, plan, günlükler, sanal parçalar…).
        e.reset()
        for d in state.documents:                # kayıtlı dava yeniden taranmaz: adlar burada kaydedilir
            gunluk_maske.belge_adi_kaydet(d.original_name)
            gunluk_maske.belge_adi_kaydet(Path(d.path).name)
        e.petition = state.petition_path
        e.client_folder = state.client_folder
        e.output_dir = state.output_dir
        e.use_llm = state.use_llm
        e.ocr = state.ocr
        e.threshold = state.threshold
        e.translate_enabled = state.translate_enabled and features.yerel_ceviri_etkin()
        e.export_mode = state.export_mode
        e.original_analysis = _kopya(state.original_analysis)
        e.analysis = _kopya(state.analysis)
        e.base_petition = state.base_petition
        e.current_petition = state.current_petition
        e.apply_fix = state.apply_fix
        e.add_table = state.add_table
        e.added_annex_numbers = list(state.added_annex_numbers)
        e.include_foreign = {(int(a), int(b)) for a, b in state.include_foreign}
        e.cevaplanan_atiflar = {(int(a), int(b)) for a, b in state.cevaplanan_atiflar}   # eski oturumda alan yok -> boş
        e.delil_modu = _gecerli_delil_ek(state.delil_ek_cevabi)
        e.onceki_son_ek_no = gecerli_onceki_son(state.onceki_son_ek_no)   # P1: eski oturumda alan yok -> 0
        e.devam_cevabi = _gecerli_devam(state.devam_cevabi)
        e.documents = [d.model_copy(deep=True) for d in state.documents]
        e.matching = _kopya(state.matching)
        e.translations = {k: v.model_copy(deep=True) for k, v in state.translations.items()}
        e.unsupported_files = list(state.unsupported_files)
        e.acilamayanlar = []
        # `reset()` bu kümeleri boşalttığı için sonradan yazılır (sanal parçalar geri gelmeli).
        e._custom_segments = set(state.custom_segment_ids)
        e._remainder_segments = set(state.remainder_segment_ids)
        try:
            e.duplicate_groups = find_duplicate_groups(e.documents)
        except Exception:  # noqa: BLE001 — belge listesi eksik/bozuksa oturum yine açılmalı
            log.warning("Birebir aynı belge grupları hesaplanamadı", exc_info=True)
            e.duplicate_groups = []
        e._undo_stack.clear()
        e._invalidate_label_cache()
        self.stage = state.stage
        self.decision_log = [k.model_copy(deep=True) for k in state.decision_log]

    # ------------------------------------------------------------ dosya (kaydet/yükle)
    def save(self, path: Optional[Path] = None) -> Path:
        """Oturumu JSON dosyasına atomik olarak yazar; yazılan dosyanın yolunu döndürür.

        Varsayılan konum ``engine.work_dir / "ekle_oturum.json"``. Yazım önce ``.tmp``
        dosyasına yapılır, sonra ``os.replace`` ile yerine taşınır (yarım dosya kalmaz).
        """
        hedef = Path(path) if path is not None else (self.engine.work_dir / "ekle_oturum.json")
        hedef.parent.mkdir(parents=True, exist_ok=True)
        durum = self.to_state()
        durum.saved_at = datetime.now()
        gecici = hedef.with_name(hedef.name + ".tmp")
        gecici.write_text(durum.model_dump_json(indent=1), encoding="utf-8")
        os.replace(gecici, hedef)
        log.info("Oturum kaydedildi: %s", hedef)
        return hedef

    @classmethod
    def load(cls, path: Path, engine: Optional[EkleController] = None) -> tuple["CaseSession", list[str]]:
        """Yeni bir oturum kurup dosyadan yükler; ``(oturum, uyarılar)`` döner."""
        oturum = cls(engine=engine)
        return oturum, oturum.load_into(path)

    def load_into(self, path: Path) -> list[str]:
        """Kayıtlı oturumu VAR OLAN denetleyiciye yükler; kullanıcıya gösterilecek uyarıları döndürür."""
        yol = Path(path)
        if not yol.is_file():
            raise ValueError(f"Oturum dosyası bulunamadı: {yol}")
        try:
            metin = yol.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"Oturum dosyası okunamadı: {yol}") from exc
        try:
            durum = CaseSessionState.model_validate_json(metin)
        except Exception as exc:  # noqa: BLE001 — pydantic ayrıntısı kullanıcıya gösterilmez
            raise ValueError(f"Oturum dosyası bozuk ya da geçersiz: {yol}") from exc
        if durum.schema_version > 1:
            raise ValueError("Bu oturum daha yeni bir sürümle kaydedilmiş.")
        if durum.petition_path is None or not os.path.isfile(_plat_dosya.erisim_yolu(durum.petition_path)):
            raise ValueError("Oturumdaki dilekçe dosyası bulunamadı; dosya taşınmış olabilir.")
        if durum.client_folder is None or not os.path.isdir(_plat_dosya.erisim_yolu(durum.client_folder)):
            raise ValueError("Oturumdaki müvekkil klasörü bulunamadı; klasör taşınmış olabilir.")

        uyarilar: list[str] = []
        if _paragraf_duzeni_eski_mi(durum):
            try:
                _paragraf_duzenini_yenile(durum)
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"Oturumdaki dilekçe yeniden analiz edilemedi: {exc}") from exc
            uyarilar.append(PARAGRAF_DUZENI_UYARISI)
            log.warning("Eski paragraf düzeniyle kaydedilmiş oturum: dilekçe yeniden analiz edildi")
        # Çalışma kopyaları (work_dir altındaki PDF'ler) silinmişse klasör yeniden okunmalı:
        # aşama en çok DECIDED'e indirilir, index() ile belgeler yeniden üretilir.
        if any(not Path(d.path).is_file() for d in durum.documents):
            uyarilar.append(YENIDEN_OKUMA_UYARISI)
            durum.stage = _asama_indir(durum.stage, SessionStage.DECIDED)
            # Aşama MATCHED'in altına indiyse eski eşleştirme geçersizdir: denetleyicide de
            # bırakılmaz (D1/KUSUR-1). Böylece arayüzdeki ağaç boş görünür ve düzenleme
            # denemeleri sessizce eski veriye yazmaz.
            if durum.stage != SessionStage.MATCHED:
                durum.matching = None
        # D5/KUSUR-9: aşama eşleştirme sonrası ama eşleşme verisi yok/boş → dosya tutarsız.
        # Durum UYGULANMAZ (ValueError yerine anlaşılır uyarı döner; arayüz kutuda gösterir).
        if durum.stage in (SessionStage.MATCHED, SessionStage.EXPORTED):
            ek_var = bool(durum.analysis is not None and durum.analysis.annexes)
            eslesme_var = durum.matching is not None and bool(durum.matching.matches)
            if durum.matching is None or (ek_var and not eslesme_var):
                uyarilar.append(TUTARSIZ_OTURUM_UYARISI)
                log.warning("Tutarsız oturum dosyası reddedildi: %s", yol)
                return uyarilar
        # Render edilmiş çeviri PDF'i olmayan çeviriler düşülür.
        eksik_ceviri = [k for k, t in durum.translations.items()
                        if t.pdf_path is not None and not Path(t.pdf_path).is_file()]
        if eksik_ceviri:
            for anahtar in eksik_ceviri:
                durum.translations.pop(anahtar, None)
            uyarilar.append("Bazı çeviri dosyaları bulunamadı; o çeviriler yok sayılacak.")

        self.restore_state(durum)
        if self.engine.ceviri_bayraklarini_uyumla():
            uyarilar.append("Bu sürümde yerel çeviri yok; kayıtlı oturumdaki çeviri işaretleri yok sayıldı, "
                            "yabancı belgeler orijinal haliyle eklenecek.")
        log.info("Oturum yüklendi: %s (%d uyarı)", yol, len(uyarilar))
        return uyarilar
