"""EKLE modülleri arasındaki veri sözleşmesi.

Akış:
    parsers.petition_analyzer   -> PetitionAnalysis (PetitionAnnex[], ConsistencyIssue[])
    parsers.client_folder_indexer -> ClientDocument[] (PageText[])
    ai_local.document_splitter  -> ClientDocument.segments (DocumentSegment[])
    ai_local.matcher            -> MatchingReport (MatchResult[], unmatched_documents)
    ui                          -> kullanıcı onayı / sıralama / çeviri seçimi
    pdf_engine                  -> ExportPlan (ExportPlanItem[]) + ExportConfig -> ExportResult

Kurallar:
    * Sayfa indeksleri 0 tabanlı ve kapsayıcıdır (page_start=0, page_end=2 -> 1-3. sayfalar).
    * Güven skorları 0-100 aralığındadır.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator


def _new_id() -> str:
    return uuid4().hex


class _Base(BaseModel):
    model_config = ConfigDict(validate_assignment=True, use_enum_values=False)


# --------------------------------------------------------------------------- #
# Enum'lar
# --------------------------------------------------------------------------- #


class FileType(str, Enum):
    PDF = "pdf"
    DOCX = "docx"
    UDF = "udf"
    DOC = "doc"      # eski biçimler: dilekçe (K11) ve müvekkil klasöründeki ek belge
    RTF = "rtf"
    ODT = "odt"
    IMAGE = "image"
    EML = "eml"
    MSG = "msg"
    ZIP = "zip"
    OTHER = "other"


class ReferenceKind(str, Enum):
    EVIDENCE_LIST = "evidence_list"        # Dilekçe sonundaki "Deliller/Ekler" listesi
    INLINE_TAG = "inline_tag"              # (EK-1), (Ek 2: ...)
    NATURAL_LANGUAGE = "natural_language"  # "ekinde sunulan sözleşme..."


class ExtractionMethod(str, Enum):
    REGEX = "regex"
    LLM = "llm"
    HYBRID = "hybrid"
    MANUAL = "manual"


class ConsistencyIssueType(str, Enum):
    DUPLICATE_NUMBER = "duplicate_number"    # İki farklı belgeye EK-1 denmesi
    SKIPPED_NUMBER = "skipped_number"        # EK-1'den EK-3'e geçiş
    OUT_OF_ORDER = "out_of_order"            # Metinde ilk geçiş sırası numara sırasıyla uyuşmuyor
    MISSING_IN_LIST = "missing_in_list"      # Metinde atıf var, delil listesinde yok
    MISSING_IN_TEXT = "missing_in_text"      # Listede var, metinde hiç atıf yok (bilgi amaçlı)
    TABLE_TEXT_MISMATCH = "table_text_mismatch"  # Tabloda EK-1 "Sözleşme", metinde EK-1 "Fatura" olarak anılıyor
    UNREAD_REGION = "unread_region"          # K4a (bilgi amaçlı): okunmayan Word bölgesinde (üst/alt bilgi) ek atfı var
    SAME_DOCUMENT_TWO_NUMBERS = "same_document_two_numbers"  # K8 (bilgi amaçlı): aynı belge iki farklı ek numarasıyla anılmış görünüyor; numara önerisi/soru yok
    # Delil/Ek ayrı dizi (kullanıcı cevabı "iki ayrı dizi"): Delil dizisinin kendi denetimi. Bilgi amaçlıdır; numara
    # düzeltmesi Delil dizisinde YAPILMAZ ve numaralandırma sorusunu tetiklemez (annex_numbers = Delil numaraları).
    DELIL_DUPLICATE_NUMBER = "delil_duplicate_number"
    DELIL_SKIPPED_NUMBER = "delil_skipped_number"
    DELIL_OUT_OF_ORDER = "delil_out_of_order"
    # P4 (S28): yabancı/tahkim etiket aileleri ("Exhibit C-1", "Annex 1", "Appendix A" …). Her ailenin dizisi kendi içinde
    # denetlenir; YALNIZ bilgi uyarısıdır (numara önerisi/soru yok). annex_numbers = ailedeki etiket numaraları
    # (harfli etiketlerde A=1, B=2 …); mesaj etiketi okunur biçimde ("Exhibit C-2") yazar.
    LABEL_DUPLICATE_NUMBER = "label_duplicate_number"
    LABEL_SKIPPED_NUMBER = "label_skipped_number"
    LABEL_OUT_OF_ORDER = "label_out_of_order"


#: Numaralandırma sorusunu tetikleyen (otomatik düzeltme önerilen) türler; diğer tüm türler bilgi amaçlıdır ve
#: ana penceredeki bilgi şeridinde gösterilir.
NUMBERING_ISSUE_TYPES = frozenset({
    ConsistencyIssueType.DUPLICATE_NUMBER,
    ConsistencyIssueType.SKIPPED_NUMBER,
    ConsistencyIssueType.OUT_OF_ORDER,
})

#: "Delil N" ile "Ek N" aynı dilekçede birlikte geçince sorulan sorunun geçerli cevapları.
DELIL_EK_AYRI = "ayri"    # iki ayrı numara dizisi
DELIL_EK_TEK = "tek"      # tek dizi (Delil N = Ek N)
DELIL_EK_CEVAPLARI = (DELIL_EK_AYRI, DELIL_EK_TEK)

#: P1 (S25): "ekler EK-k'dan başlıyor, önceki dilekçenin devamı mı?" sorusunun cevapları.
DEVAM_EVET = "evet"
DEVAM_HAYIR = "hayir"
DEVAM_CEVAPLARI = (DEVAM_EVET, DEVAM_HAYIR)


class MatchStatus(str, Enum):
    AUTO = "auto"                    # Motorun önerisi, henüz onaylanmadı
    USER_CONFIRMED = "user_confirmed"
    USER_REJECTED = "user_rejected"
    MANUAL = "manual"                # Kullanıcı elle atadı (ör. çekmeceden "Yeni Ek" ile)


class PageVariant(str, Enum):
    TRANSLATION = "translation"   # "... TR"
    ORIGINAL = "original"         # "... Orijinal"
    SINGLE = "single"             # Çeviri yok, belge kendisi


class ExportMode(str, Enum):
    SINGLE_MERGED = "single_merged"      # Seçenek 1
    SEPARATE_FOLDER = "separate_folder"  # Seçenek 2
    BOTH = "both"                        # Seçenek 3 (+ sıkıştırma)
    UYAP_PACKED = "uyap_packed"          # Seçenek 4: en fazla N dosya, her biri < M MB


# --------------------------------------------------------------------------- #
# Dilekçe tarafı
# --------------------------------------------------------------------------- #


class AnnexReference(_Base):
    """Dilekçe metnindeki tek bir ek atfı."""

    kind: ReferenceKind
    raw_text: str = Field(description="Metinde yakalanan ham ifade, ör. '(EK-1)'")
    annex_number: Optional[int] = Field(default=None, ge=1, description="Doğal dil atıflarında None olabilir")
    paragraph_index: int = Field(ge=0, description="Belge içindeki paragraf sırası")
    char_start: int = Field(ge=0, description="Paragraf içi başlangıç ofseti")
    char_end: int = Field(ge=0)
    context: str = Field(default="", description="Atfın geçtiği cümle (LLM ve UI için)")
    method: ExtractionMethod = ExtractionMethod.REGEX

    @model_validator(mode="after")
    def _offsets(self) -> "AnnexReference":
        if self.char_end < self.char_start:
            raise ValueError("char_end, char_start'tan küçük olamaz")
        return self


class PetitionAnnex(_Base):
    """Dilekçede tanımlanan tek bir ek (EK-n)."""

    id: str = Field(default_factory=_new_id)
    annex_number: int = Field(ge=1)
    title: str = Field(description="Belge niteliği, ör. 'Kira Sözleşmesi'")
    evidence_subject: str = Field(default="", description="İspat konusu (HMK tablosu 3. sütun)")
    expected_dates: list[date] = Field(default_factory=list, description="Atıfta geçen tarihler (eşleştirme ipucu)")
    expected_amounts: list[str] = Field(default_factory=list, description="Ör. '15.000 USD'")
    references: list[AnnexReference] = Field(default_factory=list)
    in_evidence_list: bool = Field(default=False, description="Sondaki delil listesinde yer alıyor mu")
    is_user_added: bool = Field(default=False, description="Çekmeceden 'Yeni Ek' olarak eklendi")
    quoted_text: str = Field(
        default="", description="Dilekçede atfın hemen önünde alıntılanan görselin OCR metni (ekin parmak izi)")
    method: ExtractionMethod = ExtractionMethod.HYBRID
    etiket: str = Field(
        default="",
        description="P4: dilekçedeki yabancı/tahkim etiketi, ör. 'Exhibit C-1', 'Annex 2', 'Appendix A'. Doluysa damga, "
                    "dosya adı ve fihrist EK-N yerine bunu kullanır; annex_number yalnız dahili sıra numarasıdır "
                    "(EK dizisiyle çakışmaz). Boş = olağan 'EK-N' eki")
    etiket_ailesi: str = Field(
        default="", description="P4: etiketin numara ailesi anahtarı ('exhibit-c', 'annex', 'appendix-letter' …); boş = EK ailesi")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def label(self) -> str:
        return self.etiket or f"EK-{self.annex_number}"


class ConsistencyIssue(_Base):
    type: ConsistencyIssueType
    annex_numbers: list[int] = Field(default_factory=list)
    references: list[AnnexReference] = Field(default_factory=list)
    message: str = Field(description="Kullanıcıya gösterilecek Türkçe açıklama")


class NumberingFix(_Base):
    """Okuma sırasına göre önerilen yeniden numaralandırma. Kullanıcı onaylarsa docx_updater uygular."""

    mapping: dict[int, int] = Field(description="eski numara -> yeni numara")
    affected_references: list[AnnexReference] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_noop(self) -> bool:
        return all(k == v for k, v in self.mapping.items())


class ReferenceVerdict(_Base):
    """Y1: yerel yapay zekâ sınıflayıcısının tek bir şüpheli/aday atıf (ya da önerilen ek) için kararı.

    Karar yalnız ÖNERİDİR: avukat onaylamadan (B) ya da güven eşiğini aşmadan (C) hiçbir ek eklenmez/çıkarılmaz.
    Dayanak şartı (src/ai_local/atif_siniflayici.py): ``alinti`` dilekçe paragrafında birebir bulunmak, karar
    ``bu_dilekce`` ise ``ek_no`` alıntıda geçmek ve atfın numarasıyla çelişmemek zorundadır; sağlanmayan sonuç
    üretilmez (atılır)."""

    anahtar: tuple[int, int] = Field(
        description="kaynak='supheli': foreign_key (paragraf, sıra>=0); 'aday': candidate_key (paragraf, -(grup+1)); "
                    "'oneri': (paragraf, atfın karakter başlangıcı)")
    kaynak: str = Field(default="supheli", description="supheli | aday | oneri (suggested_annexes)")
    karar: str = Field(description="bu_dilekce | baska_belge | atif_degil")
    ek_no: Optional[int] = Field(default=None, ge=1)
    alinti: str = Field(default="", description="Dilekçeden birebir kısa parça (dayanak)")
    gerekce: str = Field(default="", description="Tek cümle Türkçe gerekçe")
    guven: float = Field(default=0.0, ge=0, le=100)
    model: str = Field(default="", description="Kararı üreten yerel model")

    @field_validator("karar")
    @classmethod
    def _karar_gecerli(cls, v: str) -> str:
        if v not in ("bu_dilekce", "baska_belge", "atif_degil"):
            raise ValueError("karar: bu_dilekce | baska_belge | atif_degil")
        return v


class EtiketAilesi(_Base):
    """P4: dilekçede kullanılan yabancı/tahkim etiket ailesi (özet). Aileler birbirine karışmaz; her ailenin dizisi
    kendi içinde denetlenir. Numara düzeltme önerisi üretilmez."""

    anahtar: str = Field(description="Aile anahtarı: 'exhibit-c', 'exhibit-r', 'cla', 'rla', 'exhibit', 'annex', 'appendix-letter' …")
    onek: str = Field(description="Okunur önek: 'Exhibit C-', 'Annex ', 'Appendix ' …")
    harfli: bool = Field(default=False, description="Etiketler harfli (Appendix A); sıra denetiminde A=1, B=2")
    etiketler: list[str] = Field(default_factory=list, description="Okunur etiketler, sıralı: ['Exhibit C-1', 'Exhibit C-2']")
    annex_numbers: list[int] = Field(default_factory=list, description="Etiketlerin dahili ek numaraları (etiketlerle paralel)")


class PetitionAnalysis(_Base):
    source_path: Path
    file_type: FileType
    full_text: str
    paragraphs: list[str] = Field(default_factory=list)
    annexes: list[PetitionAnnex] = Field(default_factory=list)
    issues: list[ConsistencyIssue] = Field(default_factory=list)
    proposed_fix: Optional[NumberingFix] = None
    suggested_annexes: list[PetitionAnnex] = Field(
        default_factory=list,
        description="Numaralı atıf yokken '… ekinde sunulan …' gibi ifadelerle anılan belgeler; ek sayılmaz, "
                    "kullanıcı onaylarsa eklere alınır")
    foreign_references: list[AnnexReference] = Field(
        default_factory=list,
        description="Başka bir belgenin ekine işaret ediyor gibi görünen atıflar ('Dava Dilekçemize Ek-16'). "
                    "Varsayılan olarak ek sayılmaz; kullanıcıya sorulur")
    candidate_references: list[AnnexReference] = Field(
        default_factory=list,
        description="K3 yakalama ağı: kural yolunun almadığı ama ek atfına benzeyen ifadeler ('ek-1', 'Delil 2', "
                    "'3 nolu ek', 'Ek (1)'). Varsayılan olarak ek sayılmaz; kullanıcıya sorulur. Aynı gruptaki "
                    "numaralar tek anahtar (petition_analyzer.candidate_key) taşır")
    reference_verdicts: list[ReferenceVerdict] = Field(
        default_factory=list,
        description="Y1: yerel yapay zekâ sınıflayıcısının şüpheli/aday atıflar ve önerilen ekler için kararları "
                    "(B: pencerede ön-işaret; C: güven eşiğini aşanlar otomatik). Boş = A yolu / yapay zekâ yok")
    has_evidence_table: bool = False
    delil_ek_birlikte: bool = Field(
        default=False,
        description="Aynı dilekçede hem 'Delil/Belge N' hem 'Ek N' etiketleri (kural yolunda kabul edilenler) geçiyor: "
                    "iki ayrı seri mi tek seri mi sorusu sorulur (denetleyici delil_ek_question). Eski kayıtlarda False")
    delil_numaralari: list[int] = Field(
        default_factory=list,
        description="delil_ek_birlikte ise Delil/Belge etiketli atıflardaki numaralar (sıralı, tekil); yalnız sayılar, "
                    "soru metnine örnek olarak girer")
    etiket_aileleri: list[EtiketAilesi] = Field(
        default_factory=list,
        description="P4: dilekçede bulunan yabancı/tahkim etiket aileleri ('Exhibit C-1', 'Annex 1', 'Appendix A' …); bu "
                    "ailelerin ekleri annexes içinde etiket/etiket_ailesi dolu olarak yer alır. Eski kayıtlarda boş")
    onceki_son_ek_no: int = Field(
        default=0, ge=0,
        description="P1 (S25): analizde UYGULANAN 'önceki dilekçenin son ek numarası' (0 = yok / ilk dilekçe). N>0 ise ek "
                    "numaraları N+1'den başlar: tutarlılık denetimi ve okuma sırasına göre numara önerisi N+1'den kurulur, "
                    "metinde geçen <=N numaralı EK atıfları bu dilekçenin eki sayılmaz (foreign_references'a düşer). "
                    "Eski kayıtlarda 0")
    devam_adayi_ilk_no: Optional[int] = Field(
        default=None, ge=2,
        description="P1 (S25) otomatik fark etme: ayar 0 iken dilekçedeki ilk ek numarası k>1 ve k..m ardışık/tutarlıysa k. "
                    "Doluyken 1..k-1 için atlama uyarısı ve 1'den yeniden numaralandırma önerisi ÜRETİLMEZ; kullanıcıya "
                    "'önceki son ek no k-1 olarak ayarlansın mı?' sorulur (controller.devam_question). Eski kayıtlarda None")
    paragraph_map_version: int = Field(
        default=1,
        description="K4: paragraf dizini düzeni. 1 = yalnız gövde paragrafları (K4 öncesi, eski kayıtlar); "
                    "2 = mantıksal paragraflar (gövde + tablo + sdt + dipnot + metin kutusu; "
                    "src/parsers/docx_paragraphs.py). Oturum yüklenirken eski düzenle kaydedilmiş analizin "
                    "paragraf anahtarları (yabancı/aday atıf cevapları) bu alana bakılarak geçersiz sayılır")
    evidence_list_paragraph_range: Optional[tuple[int, int]] = Field(
        default=None, description="Sondaki delil listesinin paragraf aralığı (kapsayıcı)"
    )
    petition_type: Optional[str] = Field(
        default=None,
        description="Dilekçenin türü (başlık/KONU satırından, kural tabanlı): dava, cevap, cevaba_cevap, ikinci_cevap, "
                    "beyan, istinaf, temyiz, itiraz, bilirkisi_itiraz; belirlenemezse None. 'Dava dilekçemize Ek-3' "
                    "ifadesinin bu dilekçeyi mi önceki bir dilekçeyi mi gösterdiğini ayırmak için kullanılır")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def needs_numbering_confirmation(self) -> bool:
        return any(i.type in NUMBERING_ISSUE_TYPES for i in self.issues)

    @property
    def etiket_oneki(self) -> str:
        """Kullanıcıya gösterilen numara etiketinin öneki: dilekçe ekleri YALNIZ "Delil N" / "Belge N" diye anıyorsa
        "Delil " / "Belge ", aksi hâlde "EK-" (Ek ve Delil karışıksa da "EK-": tek liste). Yalnız mesaj/etiket metnini
        etkiler; numaralar ve damga değişmez."""
        ilk = [c.lower() for a in self.annexes if not a.etiket for r in a.references if r.kind == ReferenceKind.INLINE_TAG
               for c in [next((ch for ch in r.raw_text if ch.isalpha()), "")] if c]   # "(Delil 2)" -> "D"
        if ilk and all(c in ("d", "b") for c in ilk):
            return "Belge " if set(ilk) == {"b"} else "Delil "
        return "EK-"

    @property
    def info_notes(self) -> list[ConsistencyIssue]:
        """Bilgi amaçlı uyarılar (numaralandırma sorusunu tetiklemeyenler): ana penceredeki bilgi şeridi bunları gösterir.
        Soru sormaz, işi durdurmaz. Şu an: MISSING_IN_LIST, MISSING_IN_TEXT, TABLE_TEXT_MISMATCH, UNREAD_REGION,
        SAME_DOCUMENT_TWO_NUMBERS, DELIL_* (numaralandırma türlerinin tümleyeni)."""
        return [i for i in self.issues if i.type not in NUMBERING_ISSUE_TYPES]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def consistency_report(self) -> "ConsistencyReport":
        return ConsistencyReport(issues=self.issues, etiket=self.etiket_oneki)


class ConsistencyReport(_Base):
    """UI onay penceresi ve kabul testleri için tutarlılık özeti."""

    issues: list[ConsistencyIssue] = Field(default_factory=list)
    etiket: str = Field(default="EK-", description="Etiket öneki: 'EK-' | 'Delil ' | 'Belge ' (PetitionAnalysis.etiket_oneki)")

    def _numbers(self, t: ConsistencyIssueType) -> list[int]:
        return sorted({n for i in self.issues if i.type == t for n in i.annex_numbers})

    @computed_field  # type: ignore[prop-decorator]
    @property
    def missing_annexes(self) -> list[str]:
        """Atlanan ek etiketleri, ör. ['EK-3']."""
        return [f"{self.etiket}{n}" for n in self._numbers(ConsistencyIssueType.SKIPPED_NUMBER)]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def duplicate_annexes(self) -> list[str]:
        return [f"{self.etiket}{n}" for n in self._numbers(ConsistencyIssueType.DUPLICATE_NUMBER)]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_missing_numbers(self) -> bool:
        return bool(self.missing_annexes)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_duplicates(self) -> bool:
        return bool(self.duplicate_annexes)


# --------------------------------------------------------------------------- #
# Müvekkil belgeleri tarafı
# --------------------------------------------------------------------------- #


class PageText(_Base):
    page_index: int = Field(ge=0)
    text: str = ""
    ocr_applied: bool = False
    ocr_confidence: Optional[float] = Field(default=None, ge=0, le=100)
    rotation_applied: int = Field(default=0, description="Yön düzeltmesi: 0/90/180/270")
    deskew_angle: float = Field(default=0.0, description="Uygulanan eğiklik düzeltmesi (derece)")

    @field_validator("rotation_applied")
    @classmethod
    def _rotation(cls, v: int) -> int:
        if v not in (0, 90, 180, 270):
            raise ValueError("rotation_applied 0/90/180/270 olmalı")
        return v


class DocumentSegment(_Base):
    """Bir ClientDocument içindeki mantıksal alt belge (Karar 1, sanal bölme)."""

    id: str = Field(default_factory=_new_id)
    document_id: str
    source_file: str = Field(default="", description="Kaynak dosyanın adı (ClientDocument.original_name)")
    page_start: int = Field(ge=0)
    page_end: int = Field(ge=0)
    doc_type: str = Field(default="", description="Ör. 'Sözleşme', 'Dekont', 'Fatura'")
    title: str = ""
    summary: str = ""
    language: str = Field(default="tr", description="ISO 639-1")
    detected_dates: list[date] = Field(default_factory=list)
    detected_amounts: list[str] = Field(default_factory=list)
    split_confidence: float = Field(default=100.0, ge=0, le=100)
    is_virtual: bool = Field(default=False, description="True: auto-split ile üretildi; False: dosyanın tamamı")

    @model_validator(mode="after")
    def _range(self) -> "DocumentSegment":
        if self.page_end < self.page_start:
            raise ValueError("page_end, page_start'tan küçük olamaz")
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def page_count(self) -> int:
        return self.page_end - self.page_start + 1

    @computed_field  # type: ignore[prop-decorator]
    @property
    def page_range(self) -> tuple[int, int]:
        """1 tabanlı, kapsayıcı sayfa aralığı (UI ve raporlar için)."""
        return (self.page_start + 1, self.page_end + 1)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def needs_translation(self) -> bool:
        return self.language.lower() != "tr"

    def display_range(self) -> str:
        """UI için 1 tabanlı gösterim: 'Sayfa 1-3' / 'Sayfa 4'."""
        a, b = self.page_start + 1, self.page_end + 1
        return f"Sayfa {a}" if a == b else f"Sayfa {a}-{b}"


class ClientDocument(_Base):
    id: str = Field(default_factory=_new_id)
    path: Path = Field(description="Diskteki dosya ya da arşivden çıkarılmış geçici kopya")
    original_name: str
    file_type: FileType
    sha256: str
    size_bytes: int = Field(ge=0)
    parent_id: Optional[str] = Field(default=None, description="ZIP/EML içinden çıktıysa kapsayıcı belgenin id'si")
    page_count: int = Field(default=0, ge=0)
    pages: list[PageText] = Field(default_factory=list)
    segments: list[DocumentSegment] = Field(default_factory=list)
    language: str = Field(default="tr", description="Baskın dil, ISO 639-1")
    errors: list[str] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_compound(self) -> bool:
        return len(self.segments) > 1

    @model_validator(mode="after")
    def _segments_in_bounds(self) -> "ClientDocument":
        for s in self.segments:
            if s.document_id != self.id:
                raise ValueError(f"Segment {s.id} başka bir belgeye ait")
            if self.page_count and s.page_end >= self.page_count:
                raise ValueError(f"Segment {s.id} sayfa sınırını aşıyor")
        return self


# --------------------------------------------------------------------------- #
# Eşleştirme
# --------------------------------------------------------------------------- #


class MatchEvidence(_Base):
    """Gerekçenin yapılandırılmış parçası, ör. field='tarih', value='12.04.2024'."""

    field: str
    value: str
    weight: float = Field(default=0.0, ge=0, le=100, description="Skora katkısı")


class MatchResult(_Base):
    id: str = Field(default_factory=_new_id)
    annex_number: int = Field(ge=1)
    document_id: str
    segment_id: Optional[str] = Field(default=None, description="None: belgenin tamamı")
    confidence: float = Field(ge=0, le=100)
    rationale: str = Field(description="Ör. 'Tarih 12.04.2024 ve 15.000 USD tutarı eşleşti'")
    evidence: list[MatchEvidence] = Field(default_factory=list)
    status: MatchStatus = MatchStatus.AUTO
    order_in_annex: int = Field(default=1, ge=1, description="Ek içindeki sıra")
    translate: bool = Field(default=False, description="UI'daki 'Çeviri Yap' kutusu")
    part_of: Optional[str] = Field(
        default=None,
        description="Ayrı dosyada gelen aynı belgenin parçası (kapak sayfası, devam dosyası): ana eşleşmenin id'si. "
                    "Parçalar ana belgenin Belge No.'sunu ve damgasını paylaşır.")


class UnmatchedDocument(_Base):
    """Açıkta Kalan Belgeler çekmecesindeki satır."""

    document_id: str
    segment_id: Optional[str] = None
    filename: str = Field(default="", description="Kaynak dosyanın adı (ClientDocument.original_name)")
    page_range: Optional[tuple[int, int]] = Field(default=None, description="1 tabanlı; segment ise dolu")
    best_candidate_annex: Optional[int] = Field(default=None, description="Eşik altında kalan en iyi aday")
    best_candidate_score: float = Field(default=0.0, ge=0, le=100)


class MatchingReport(_Base):
    matches: list[MatchResult] = Field(default_factory=list)
    unmatched_documents: list[UnmatchedDocument] = Field(default_factory=list)
    unmatched_annexes: list[int] = Field(default_factory=list, description="Hiç belge bulunamayan ek numaraları")
    threshold: float = Field(default=60.0, ge=0, le=100)

    def for_annex(self, annex_number: int) -> list[MatchResult]:
        """Reddedilenler hariç, ek içindeki sıraya göre."""
        items = [
            m for m in self.matches
            if m.annex_number == annex_number and m.status != MatchStatus.USER_REJECTED
        ]
        return sorted(items, key=lambda m: m.order_in_annex)

    def doc_numbers(self, annex_number: int) -> tuple[dict[str, int], int]:
        """({match.id: Belge No.}, ekteki belge sayısı). Parçalar (part_of) ana belgenin numarasını alır;
        ana belgesi reddedilmiş/eksik parça kendi başına belge sayılır."""
        items = self.for_annex(annex_number)
        ids = {m.id for m in items}
        mains = [m for m in items if not (m.part_of and m.part_of in ids)]
        no = {m.id: k for k, m in enumerate(mains, 1)}
        for m in items:
            if m.id not in no:
                no[m.id] = no.get(m.part_of, 1)
        return no, len(mains)


# --------------------------------------------------------------------------- #
# Çeviri / damga / dışa aktarma
# --------------------------------------------------------------------------- #

STAMP_RGB: tuple[int, int, int] = (200, 0, 0)


def stamp_label(annex_number: int, doc_no: int, docs_in_annex: int, variant: PageVariant, etiket: str = "") -> str:
    """Karar 4 damga metni.

    - Çevirisiz, tek belge      -> 'EK-3'
    - Çevirisiz, çok belge      -> 'EK-3 Belge No. 2'
    - Çevirili, tek belge       -> 'EK-3 TR' / 'EK-3 Orijinal'
    - Çevirili, çok belge       -> 'EK-3 Belge No. 2 TR' / 'EK-3 Belge No. 2 Orijinal'

    ``etiket`` (P4) doluysa "EK-N" yerine dilekçedeki etiket kullanılır ('Exhibit C-1 Belge No. 2 TR').
    """
    base = etiket.strip() or f"EK-{annex_number}"
    if docs_in_annex > 1:
        base += f" Belge No. {doc_no}"
    if variant == PageVariant.TRANSLATION:
        return f"{base} TR"
    if variant == PageVariant.ORIGINAL:
        return f"{base} Orijinal"
    return base


class TranslationResult(_Base):
    document_id: str
    segment_id: Optional[str] = None
    source_language: str
    target_language: str = "tr"
    translated_text: str
    pdf_path: Optional[Path] = Field(default=None, description="Çevirinin render edildiği geçici PDF")
    model: str = ""


class ExportPlanItem(_Base):
    """Nihai çıktıdaki tek bir blok (bir belgenin TR ya da Orijinal ya da tek hali)."""

    annex_number: int = Field(ge=1)
    annex_title: str
    annex_label: str = Field(default="", description="P4: dilekçedeki etiket ('Exhibit C-1'); boş = 'EK-N'")
    doc_no: int = Field(ge=1)
    docs_in_annex: int = Field(ge=1)
    variant: PageVariant
    source_pdf: Path = Field(description="Orijinal PDF veya çeviri PDF'i")
    page_start: int = Field(ge=0)
    page_end: int = Field(ge=0)
    match_id: Optional[str] = None

    @model_validator(mode="after")
    def _check(self) -> "ExportPlanItem":
        if self.page_end < self.page_start:
            raise ValueError("page_end, page_start'tan küçük olamaz")
        if self.doc_no > self.docs_in_annex:
            raise ValueError("doc_no, docs_in_annex'ten büyük olamaz")
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def stamp_text(self) -> str:
        return stamp_label(self.annex_number, self.doc_no, self.docs_in_annex, self.variant, self.annex_label)


class ExportPlan(_Base):
    """Sıralı blok listesi. Kural: TRANSLATION bloğu her zaman aynı belgenin ORIGINAL bloğundan hemen önce gelir."""

    items: list[ExportPlanItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _order(self) -> "ExportPlan":
        for i, it in enumerate(self.items):
            if it.variant == PageVariant.TRANSLATION:
                nxt = self.items[i + 1] if i + 1 < len(self.items) else None
                if not (
                    nxt
                    and nxt.variant == PageVariant.ORIGINAL
                    and (nxt.annex_number, nxt.doc_no) == (it.annex_number, it.doc_no)
                ):
                    raise ValueError(f"{it.stamp_text} bloğunun hemen ardından Orijinal gelmeli")
        return self


class ExportConfig(_Base):
    mode: ExportMode = ExportMode.SINGLE_MERGED
    output_dir: Path
    merged_filename: str = "Dilekce_Ekleri.pdf"
    separate_subdir: str = "UYAP_Ekler"
    separate_filename_pattern: str = Field(
        default="EK-{annex_number}_{slug}.pdf",
        description="Ayrı PDF adı; {annex_number}, {slug} yer tutucuları",
    )
    include_toc: bool = Field(default=True, description="Tıklanabilir fihrist sayfası")
    include_cover_pages: bool = Field(default=True, description="Her ek öncesi ara kapak")
    include_petition: bool = Field(
        default=False,
        description="S27: dilekçeyi birleşik PDF'in başına ekle ve dilekçedeki EK-N atıflarını eklere bağla "
                    "(varsayılan KAPALI: UYAP'ta dilekçe ayrı yüklenir; yalnız birleşik PDF'te etkilidir)")
    stamp_rgb: tuple[int, int, int] = STAMP_RGB
    stamp_font_size: float = Field(default=11.0, gt=0)
    page_scale: float = Field(default=0.93, ge=0.92, le=0.95, description="Damga için güvenli boşluk ölçeği")
    compress: bool = Field(default=False, description="Seçenek 3'te otomatik açılır")
    max_file_size_mb: float = Field(
        default=10.0, gt=0, description="UYAP tek dosya boyut sınırı (güncel değer doğrulanmalı)"
    )
    image_dpi_on_compress: int = Field(default=150, ge=72, le=300)
    uyap_max_files: int = Field(default=5, ge=1, description="UYAP'ın kabul ettiği en fazla ek dosyası sayısı")
    uyap_max_mb: float = Field(default=10.0, gt=0, description="UYAP belge başına boyut sınırı (MB, ondalık: 1 MB = 1.000.000 bayt; paketleme %95 güvenlik payı kullanır)")

    @model_validator(mode="after")
    def _both_implies_compress(self) -> "ExportConfig":
        if self.mode == ExportMode.BOTH and not self.compress:
            object.__setattr__(self, "compress", True)
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def wants_merged(self) -> bool:
        return self.mode in (ExportMode.SINGLE_MERGED, ExportMode.BOTH)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def wants_separate(self) -> bool:
        return self.mode in (ExportMode.SEPARATE_FOLDER, ExportMode.BOTH)


class PackedFileInfo(_Base):
    """UYAP_PACKED modunda üretilen tek dosyanın dökümü."""

    order: int = Field(ge=1, description="UYAP'a yükleme sırası")
    path: Path
    contents: list[str] = Field(default_factory=list, description="Ör. ['EK-1 (2. Bölüm)', 'EK-3']")
    size_mb: float = 0.0
    pages: int = 0
    compression: list[str] = Field(default_factory=list, description="Uygulanan kayıplı kademeler; boşsa sıkıştırma yok")


class ExportResult(_Base):
    merged_pdf: Optional[Path] = None
    separate_files: list[Path] = Field(default_factory=list)
    oversized_files: list[Path] = Field(default_factory=list, description="Sıkıştırmaya rağmen sınırı aşanlar")
    total_pages: int = 0
    warnings: list[str] = Field(default_factory=list)
    packed_files: list[PackedFileInfo] = Field(default_factory=list, description="UYAP_PACKED dökümü (sıralı)")
    petition_pdf: Optional[Path] = Field(
        default=None,
        description="UYAP_PACKED: dilekçenin çıktı klasörüne AYRI dosya olarak yazılan PDF'i (5 ek dosyası sınırına "
                    "katılmaz); yoksa None")


# --------------------------------------------------------------------------- #
# Dava oturumu (masaüstü ⇄ MCP); Başlık 3.2
# --------------------------------------------------------------------------- #


class SessionStage(str, Enum):
    """Dava oturumunun ilerleme aşaması (kaydedilir/açılır)."""

    NEW = "new"
    OPENED = "opened"
    ANALYZED = "analyzed"
    DECIDED = "decided"
    INDEXED = "indexed"
    MATCHED = "matched"
    EXPORTED = "exported"


class CaseSessionState(_Base):
    """Dava oturumunun kaydedilebilir durumu (masaüstü ⇄ MCP). Başlık 3.2."""

    schema_version: int = 1
    app_version: str = ""
    saved_at: Optional[datetime] = None
    stage: SessionStage = SessionStage.NEW
    petition_path: Optional[Path] = None
    client_folder: Optional[Path] = None
    output_dir: Optional[Path] = None
    use_llm: bool = True
    ocr: bool = True
    threshold: float = Field(default=60.0, ge=0, le=100)
    translate_enabled: bool = True
    export_mode: ExportMode = ExportMode.SINGLE_MERGED
    original_analysis: Optional[PetitionAnalysis] = None
    analysis: Optional[PetitionAnalysis] = None
    base_petition: Optional[Path] = None
    current_petition: Optional[Path] = None
    apply_fix: bool = False
    add_table: bool = False
    added_annex_numbers: list[int] = Field(default_factory=list)
    include_foreign: list[tuple[int, int]] = Field(default_factory=list, description="foreign_key anahtarları")
    cevaplanan_atiflar: list[tuple[int, int]] = Field(
        default_factory=list,
        description="Kullanıcının cevapladığı (evet ya da hayır) şüpheli/aday atıf anahtarları (foreign_key / candidate_key). "
                    "Cevapsız sorulan atıf varken numara önerisi üretilmez; cevaplananlar burada elenir. Eski oturumlarda "
                    "alan yoktur (boş)")
    delil_ek_cevabi: Optional[str] = Field(
        default=None, description="'Delil N' ile 'Ek N' birlikte sorusunun cevabı: 'ayri' | 'tek' | None (cevap yok). "
                                  "Eski oturumlarda alan yoktur (None)")
    onceki_son_ek_no: int = Field(
        default=0, ge=0,
        description="P1 (S25) dava ayarı: önceki dilekçenin son ek numarası (0 = yok / ilk dilekçe). Eski oturumlarda alan "
                    "yoktur (0)")
    devam_cevabi: Optional[str] = Field(
        default=None, description="P1 (S25) otomatik fark etme sorusunun cevabı: 'evet' | 'hayir' | None (cevap yok). "
                                  "Eski oturumlarda alan yoktur (None)")
    documents: list[ClientDocument] = Field(default_factory=list)
    matching: Optional[MatchingReport] = None
    translations: dict[str, TranslationResult] = Field(default_factory=dict, description="anahtar: match_id")
    custom_segment_ids: list[str] = Field(default_factory=list)
    remainder_segment_ids: list[str] = Field(default_factory=list)
    unsupported_files: list[Path] = Field(default_factory=list)
    decision_log: list[ExternalDecision] = Field(default_factory=list, description="Uygulanan dış kararların günlüğü")


# --------------------------------------------------------------------------- #
# Dış kararlar (MCP ⇄ masaüstü); Başlık 3.3
# --------------------------------------------------------------------------- #


class ExternalDecisionKind(str, Enum):
    """Dışarıdan (MCP/istemci) gönderilebilen karar türleri."""

    ASSIGN = "assign"
    UNASSIGN = "unassign"
    REPLACE = "replace"
    ADD_ANNEX = "add_annex"
    SET_TRANSLATE = "set_translate"
    APPLY_NUMBERING_FIX = "apply_numbering_fix"
    ADD_TABLE = "add_table"
    FOREIGN_ANSWER = "foreign_answer"
    ACCEPT_SUGGESTIONS = "accept_suggestions"
    DELIL_EK_ANSWER = "delil_ek_answer"


class ExternalDecision(_Base):
    """Tek bir dış karar (kullanıcı/istemci tarafından verilen düzeltme)."""

    kind: ExternalDecisionKind
    annex_number: Optional[int] = Field(default=None, ge=1)
    match_id: Optional[str] = None
    document_id: Optional[str] = None
    segment_id: Optional[str] = None
    page_range: Optional[tuple[int, int]] = Field(default=None, description="1 tabanlı, kapsayıcı")
    title: str = ""
    subject: str = ""
    value: Optional[bool] = None
    foreign_keys: list[tuple[int, int]] = Field(default_factory=list)
    delil_ek: Optional[str] = Field(default=None, description="DELIL_EK_ANSWER: 'ayri' | 'tek'")
    rationale: str = Field(min_length=1, max_length=1000, description="Kararın gerekçesi (zorunlu)")
    confidence: float = Field(default=50.0, ge=0, le=100)
    source: str = Field(default="external", max_length=60)
    geri_alindi: bool = Field(default=False, description="Karar sonradan Geri Al ile geri alındı (kayıt silinmez)")


class DecisionOutcome(_Base):
    """Tek bir dış kararın uygulama sonucu."""

    index: int = Field(ge=0, description="Gönderilen karar listesindeki sıra")
    kind: ExternalDecisionKind
    ok: bool
    message: str = ""
    match_id: Optional[str] = None
    annex_number: Optional[int] = None
