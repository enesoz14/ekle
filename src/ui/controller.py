"""EKLE arayüz denetleyicisi: GUI'den bağımsız, test edilebilir durum + iş akışı nesnesi.

Adımlar ``src.pipeline`` içindeki adım fonksiyonlarını kullanır (run_pipeline ile aynı sıra),
ancak kullanıcı onayları ``answer`` geri çağrısı üzerinden alınır.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
from uuid import uuid4
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from src import ayarlar, features, gunluk_maske, pipeline, sysinfo
from src.ai_local import atif_siniflayici
from src.plat import dosya as _plat_dosya, mac_mu
from src.models.schemas import (
    DELIL_EK_AYRI,
    DELIL_EK_CEVAPLARI,
    DEVAM_EVET,
    DEVAM_HAYIR,
    ClientDocument,
    DocumentSegment,
    FileType,
    ExportConfig,
    ExportMode,
    ExportResult,
    ExtractionMethod,
    MatchEvidence,
    MatchingReport,
    MatchResult,
    MatchStatus,
    PageVariant,
    PetitionAnalysis,
    PetitionAnnex,
    TranslationResult,
    UnmatchedDocument,
    stamp_label,
)
from src.ai_local.document_splitter import fold_text
from src.ai_local.subdoc_namer import enrich_many
from src.ui import style
from src.parsers import legacy_petition, word_kopya
from src.parsers import client_folder_indexer as indeksleyici
from src.parsers.client_folder_indexer import (DUZ_METIN_NOTU, GORUNUMLU_BICIMLER, ensure_pdf, find_duplicate_groups,
                                              find_unsupported_files)
from src.pdf_engine.uyap_exporter import slugify
from src.parsers.docx_updater import (
    has_evidence_table, hmk_194_2_uyarisi, inject_evidence_table, ispat_konusu_bos_ekler,
)
from src.pdf_engine import dilekce_koprusu
from src.pdf_engine.translator_stamper import ceviri_zaman_asimi

log = logging.getLogger("ekle.ui")


def _yol_anahtari(yol) -> str:
    """Dosya yolu karşılaştırma anahtarı: çözümlenmiş mutlak yol (Windows'ta normcase; Mac'te NFC + casefold — APFS harf duyarsız)."""
    try:
        p = Path(yol).expanduser().resolve()
    except (OSError, RuntimeError):   # çözümlenemeyen yol: olduğu gibi karşılaştırılır
        p = Path(yol)
    return _plat_dosya.yol_anahtari(str(p))

# Adım kimlikleri (arayüzdeki adım listesiyle eşleşir)
STEPS: list[tuple[str, str]] = [
    ("analyze", "Dilekçe okunuyor ve ekler tespit ediliyor"),
    ("decide", "Düzeltmeler uygulanıyor"),
    ("index", "Ek belgeler okunuyor"),
    ("split", "Birden çok belge içeren dosyalar ayrılıyor"),
    ("match", "Ekler belgelerle eşleştiriliyor"),
    ("translate", "Yabancı dildeki belgeler Türkçeye çevriliyor"),
    ("export", "Ek dosyaları hazırlanıyor"),
]
ANALYSIS_STEPS = STEPS[:5]
EXPORT_STEPS = STEPS[5:]

ProgressCb = Callable[[str, str], None]          # (step_key, mesaj)
PercentCb = Callable[[str, float, str], None]    # (step_key, 0..1, ayrıntı)
AnswerCb = Callable[[str, dict], bool]           # (soru_türü, bağlam) -> Evet/Hayır

Q_NUMBERING = "numbering"
Q_TABLE = "evidence_table"

Q_NUMBERING_TEXT = "Dilekçe metni içindeki ek numaraları okuma sırasına göre otomatik düzeltilsin mi?"
Q_TABLE_TEXT = "Dilekçe sonuna HMK standartlarında Hukuki Deliller ve Ekler Tablosu eklensin mi?"
Q_FOREIGN = "foreign_references"
Q_FOREIGN_TEXT = ("Aşağıdaki atıflar başka bir belgenin (ör. dava dilekçesi, önceki bir dilekçe, rapor) eklerine "
                  "işaret ediyor gibi görünüyor ve bu dilekçenin eki sayılmadı. Doğru mu?")
Q_CANDIDATE = "candidate_references"
Q_CANDIDATE_TEXT = ("Ek atfı olabilir — bu dilekçenin eki mi? Aşağıdaki ifadeler kesin bir ek atfı gibi okunamadı; "
                    "bu dilekçenin eki olanları işaretleyin.")
Q_DELIL_EK = "delil_ek_dizisi"
# Soru metni numaralarla birlikte `delil_ek_soru_metni` ile kurulur (yalnız numaralar; dilekçe metni yok).
Q_DELIL_EK_SECENEKLERI = (("ayri", "İki ayrı dizi"), ("tek", "Tek dizi"))
# P1 (S25): "Bu dilekçede ekler EK-k'dan başlıyor. Önceki dilekçenin devamıysa ... ayarlansın mı?"
Q_DEVAM = "onceki_son_ek_no"
EN_COK_ONCEKI_SON = 9999


def gecerli_onceki_son(deger) -> int:
    """Dava ayarı "önceki dilekçenin son ek numarası": 0..9999 tam sayı (bool, metin ve negatif değerler 0 sayılır)."""
    if isinstance(deger, bool):
        return 0
    try:
        n = int(deger)
    except (TypeError, ValueError):
        return 0
    return max(0, min(EN_COK_ONCEKI_SON, n))


def devam_soru_metni(k: int) -> str:
    """Otomatik fark etme sorusu (yalnız numaralar; dilekçe metni yok)."""
    return (f"Bu dilekçede ekler EK-{k}'dan başlıyor. Önceki dilekçenin devamıysa “önceki dilekçenin son ek numarası” "
            f"{k - 1} olarak ayarlansın mı? Evet derseniz numaralandırma EK-{k}'dan sürer (EK-1…EK-{k - 1} atlanmış "
            f"sayılmaz, 1'den yeniden numaralandırma önerilmez); Hayır derseniz numaralar 1'den başlamalıymış gibi "
            "denetlenir.")


Q_SUGGEST = "suggested_annexes"
Q_SUGGEST_TEXT = ("Dilekçede “Ek-1” gibi numaralı bir ek atfı bulunamadı. Aşağıdaki belgeler “ekinde sunulan” "
                  "gibi ifadelerle anılıyor. Bunlar ek olarak kabul edilsin mi?")


Q_MOVE = "move_document"   # "EK-4'ten alınıp buraya taşınsın mı?"


def numara_ozeti(sayilar) -> str:
    """[1, 2, 3, 5] -> "1–3, 5" (ardışık numaralar aralık olarak)."""
    s = sorted({int(n) for n in sayilar})
    parcalar: list[str] = []
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and s[j + 1] == s[j] + 1:
            j += 1
        parcalar.append(str(s[i]) if j == i else (f"{s[i]}, {s[j]}" if j == i + 1 else f"{s[i]}–{s[j]}"))
        i = j + 1
    return ", ".join(parcalar)


def delil_ek_soru_metni(delil_nolari, ek_nolari, kelime: str = "Delil") -> str:
    """"Delil N" ile "Ek N" aynı dilekçede: iki ayrı dizi mi, tek dizi mi? Gerçek numaralar örnek olarak metne girer."""
    d = numara_ozeti(delil_nolari)
    e = numara_ozeti(ek_nolari)
    ornek = ""
    if d and e:
        ornek = f" ({kelime} {d}, Ek-{e})"
    elif d:
        ornek = f" ({kelime} {d})"
    return (f"Bu dilekçede hem “{kelime} 1, 2…” hem “Ek-1, 2…” biçiminde numaralar geçiyor{ornek}. Bunlar iki ayrı "
            "numara dizisi mi (ör. Deliller tanık/bilirkişi gibi ayrı bir liste, Ekler sunulan belgeler), yoksa aynı "
            "dizinin devamı mı? Ayrı seçerseniz her dizi kendi içinde denetlenir; tek dizi seçerseniz hepsi tek ek "
            "listesi olarak sıralanır.")


def delil_ayri_uyari_metni(delil_nolari, ek_nolari=(), kelime: str = "Delil", onceden: bool = False) -> str:
    """"Ayrı dizi" sonucunun açık uyarısı: Delil belgeleri ek paketine girmez; ek olarak sunulacak delile dilekçede ek
    atfı eklenmeli. Yalnız numaralar girer (dilekçe metni yok). ``onceden``: seçimden önce gösterilen ("seçerseniz")."""
    d = numara_ozeti(delil_nolari) or "…"
    sonraki = (max((int(n) for n in ek_nolari), default=0) + 1)
    bas = "Ayrı dizi seçerseniz" if onceden else "Ayrı dizi seçtiniz"
    return (f"{bas}: dilekçedeki {kelime} {d} ek paketine dahil edilmeyecek. Bu delillerden ek olarak sunulmasını "
            f"istediğiniz varsa, dilekçede o delile bir ek atfı (ör. “EK-{sonraki}”) ekleyin; yalnız ek atfı olan "
            "belgeler pakete girer.")

# EKLE'nin varsayılan çıktı klasörü adı: indeksleme bu ağacı atlar (KUSUR-23).
EKLE_CIKTI_ADI = "EKLE_Cikti"

# Çekmecede "EK-3'e benziyor" demek için en yakın adayın en az bu kanıt puanına sahip olması gerekir.
SIMILAR_MIN_SCORE = 40.0
CANDIDATE_LIMIT = 5


_GENERIC_LINE = {"belge", "metin", "sayin", "sayın", "to", "tarih", "date", "page", "sayfa", "from", "kimden"}


_DATE_IN_LINE = re.compile(r"\(?\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b\)?")
_FIELD_TAIL = re.compile(r"\b(?:TAR[İI]H|Tarih|DATE|Date|NO|No|SAYI|Sayı)\s*:.*$")


def _tr_lower(s: str) -> str:
    return s.replace("I", "ı").replace("İ", "i").lower()


def _meaningful(line: str) -> str:
    """Başlık satırını etikete uygun hâle getirir; anlamsızsa ''. OCR/antet artıkları ('TO', 'SAYIN', '1 of 3',
    'a a ar m', '; iSTANBUL'), satır sonundaki 'TARİH : …' alanı ve tarihler atılır; BÜYÜK HARF satır düzeltilir."""
    t = _FIELD_TAIL.sub("", line or "")
    t = _DATE_IN_LINE.sub("", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" .,:;-–—|()")
    words = re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü]{3,}", t)
    if len(words) < 2 or fold_text(t) in _GENERIC_LINE or sum(len(w) for w in words) < 8:
        return ""   # tek sözcük ("iSTANBUL", "ADANA") belgeyi anlatmaz
    if t.upper() == t:   # "İNÇ KİRALAMA - CRANE RENTAL" -> "İnç kiralama - crane rental"
        tr = bool(re.search(r"[ÇĞİÖŞÜ]", t))   # İngilizce satırda I -> ı yapılmaz ("appoıntment")
        t = t[:1] + (_tr_lower(t[1:]) if tr else t[1:].lower())
    return t


def _doc_date(doc: ClientDocument, seg: DocumentSegment):
    """Belgenin kendi tarihi: ilk sayfada geçen, belgedeki en yeni tarihten 10 yıldan eski olmayan ilk tarih.
    (Metinde anılan eski kanun/doğum/kuruluş tarihleri belgenin tarihi değildir.)"""
    from datetime import date as _date, timedelta

    from src.ai_local.document_splitter import extract_dates

    limit = _date.today() + timedelta(days=366)
    dates = [d for d in seg.detected_dates if d <= limit]
    if not dates:
        return None
    top = max(dates)
    floor = _date(top.year - 10, top.month, min(top.day, 28))
    first = next((p.text for p in doc.pages if p.page_index == seg.page_start), "")
    for d in extract_dates(first):
        if floor <= d <= max(dates):
            return d
    return next((d for d in dates if d >= floor), None)


class Cancelled(Exception):
    """Kullanıcı işlemi iptal etti."""


class CancelToken:
    def __init__(self) -> None:
        self._ev = threading.Event()

    def cancel(self) -> None:
        self._ev.set()

    def reset(self) -> None:
        self._ev.clear()

    @property
    def cancelled(self) -> bool:
        return self._ev.is_set()

    def check(self) -> None:
        if self._ev.is_set():
            raise Cancelled("İşlem iptal edildi")


@dataclass
class AnnexGroup:
    annex_number: int
    title: str
    evidence_subject: str
    matches: list[MatchResult] = field(default_factory=list)
    is_user_added: bool = False

    @property
    def label(self) -> str:
        return f"EK-{self.annex_number}"

    @property
    def active_matches(self) -> list[MatchResult]:
        return [m for m in self.matches if m.status != MatchStatus.USER_REJECTED]


@dataclass
class PreviewPage:
    pdf: Path
    page_index: int          # 0 tabanlı
    stamp: Optional[str]     # damgalı önizlemede basılacak metin
    caption: str


class EkleController:
    def __init__(self, use_llm: bool = True, ocr: bool = True, threshold: float = 60.0) -> None:
        self.use_llm = use_llm
        # Arka planda yapay zekâ: True iken eşleştirme önce yapay zekâsız yapılır (sonuç hemen görünür); boş kalan
        # ekler için yapay zekâ ayrıca arka planda aranır (`refine_snapshot` / `run_refine`). Yalnız gerçek arayüz
        # açar (src/main.py); MCP, test ve ölçüm yolları eski eşzamanlı davranışı korur.
        self.background_refine = False
        self.refine_pending = False
        # Y1-Y3: yerel yapay zekâ ek-atfı sınıflayıcısı. None = ayar dosyasından (dilekce_yz_modu/esik/model); test ve
        # ölçüm yolları doğrudan atar. ``yz_istemci``: sahte Ollama istemcisi (testler); None = ollama_client.
        self.yz_modu: Optional[str] = None
        self.yz_esik: Optional[float] = None
        self.yz_model: Optional[str] = None
        self.yz_sure_sn: float = atif_siniflayici.TOPLAM_SURE_SN
        self.yz_istemci = None
        self.ocr = ocr
        self.threshold = threshold
        # P1 (S25) DAVA ayarı: önceki dilekçenin son ek numarası (0 = yok) ve otomatik fark etme sorusunun cevabı
        # ("evet" | "hayir" | None). reset()'in DIŞINDA tutulur: aynı davada yeniden analiz ayarı silmez;
        # oturumla kaydedilir/yüklenir (CaseSession.to_state / restore_state).
        self.onceki_son_ek_no: int = 0
        self.devam_cevabi: Optional[str] = None
        self.petition: Optional[Path] = None
        self.client_folder: Optional[Path] = None
        self.output_dir: Optional[Path] = None
        self.export_mode = ExportMode.SINGLE_MERGED
        self.percent_cb: Optional[PercentCb] = None   # arayüz: adım yüzdesi (iş parçacığı güvenli sinyal)
        # "Yabancı belgeler çevrilsin" (belge bazında ayrıca değiştirilebilir). Yerel çeviri askıdaysa (src/features.py) KAPALI.
        self.translate_enabled = features.yerel_ceviri_etkin()
        # S27 (P3): dilekçeyi birleşik PDF'in başına ekle ve EK-N atıflarını eklere bağla. VARSAYILAN KAPALI
        # (UYAP'ta dilekçe ayrı yüklenir); oturuma kaydedilmez, her açılışta kapalı başlar.
        self.petition_ekle = False
        self._pdf_durum: dict[str, tuple[bool, str]] = {}
        self.unsupported_files: list[Path] = []   # indekslemeye alınmayan (desteklenmeyen tür) dosyalar
        self.acilamayanlar: list[str] = []        # açılamayan klasör / okunamayan dosya adları (oturuma yazılmaz)
        self.duplicate_groups: list[list[ClientDocument]] = []   # birebir aynı (sha256) belge grupları
        self.reset()

    # Dilekçe ve klasör nereden atanırsa atansın (arayüz, oturum, kayıtlı dava, MCP), adı günlüğe yazılmadan
    # önce gizlenecek adlar arasına girer.
    @property
    def petition(self) -> Optional[Path]:
        return self._petition

    @petition.setter
    def petition(self, yol: Optional[Path]) -> None:
        if yol is not None:
            gunluk_maske.klasor_kaydet(Path(yol).parent)
            gunluk_maske.dilekce_adi_kaydet(Path(yol).name)
        self._petition = yol

    @property
    def client_folder(self) -> Optional[Path]:
        return self._client_folder

    @client_folder.setter
    def client_folder(self, yol: Optional[Path]) -> None:
        if yol is not None:
            gunluk_maske.klasor_kaydet(yol)
        self._client_folder = yol

    # ------------------------------------------------------------------ durum
    def reset(self) -> None:
        self.original_analysis: Optional[PetitionAnalysis] = None
        self.analysis: Optional[PetitionAnalysis] = None
        self.base_petition: Optional[Path] = None     # numara düzeltmesi sonrası (tablo eklenmemiş)
        self.current_petition: Optional[Path] = None  # son yazılan dilekçe
        self.documents: list[ClientDocument] = []
        self.matching: Optional[MatchingReport] = None
        self.translations: dict[str, TranslationResult] = {}
        self.plan = None
        self.export_result: Optional[ExportResult] = None
        self.apply_fix = False
        self.add_table = False
        self.son_dilekce_eklendi = False      # S27: son dışa aktarmada dilekçe birleşik PDF'in başına eklendi mi
        self.son_dilekce_baglanti: Optional[dict] = None   # S27: {atif, bulunan, bulunamayan, hedefsiz, baglanti} (yalnız sayılar)
        self.son_ispat_bos: list[int] = []     # son dışa aktarmada tabloya yazılan, ispat konusu boş ek numaraları (S26)
        self.added_annex_numbers: list[int] = []
        self.logs: list[str] = []
        # Kullanıcıya gösterilecek uyarılar (ör. hariç tutma sonrası hiç belge kalmadı — KUSUR-25c)
        self.warnings: list[str] = []
        self.include_foreign: set[tuple[int, int]] = set()
        # Madde 2: kullanıcının CEVAPLADIĞI (evet ya da hayır) şüpheli/aday atıf anahtarları; sorulan (cevapsız) atıf varken
        # numara önerisi üretilmez, cevaplananlar burada elenir (hayır denenler yeniden analizde de cevaplı kalır)
        self.cevaplanan_atiflar: set[tuple[int, int]] = set()
        self.delil_modu: Optional[str] = None            # "Delil N" + "Ek N" sorusunun cevabı: "ayri" | "tek" | None
        self.yz_bilgisi: str = ""                       # sınıflayıcı atlandıysa kısa kullanıcı bilgisi
        self._yz_mod_esik: tuple[str, float] = ("B", 90.0)   # son sınıflama anındaki mod/eşik (yeniden analizde süzme)
        self._undo_stack: list[dict] = []        # "Yerine Belge Seç" geri alma yığını
        self._custom_segments: set[str] = set()  # kullanıcının seçtiği sayfa aralığından / kalan sayfalardan üretilen sanal parçalar
        self._remainder_segments: set[str] = set()   # bunların çekmecedeki "Kalan sayfalar" olanları (alt küme)

    @property
    def work_dir(self) -> Path:
        assert self.output_dir is not None
        return self.output_dir / "_calisma"

    @property
    def ready(self) -> bool:
        return self.matching is not None and self.analysis is not None

    def can_analyze(self) -> bool:
        return bool(self.petition and self.client_folder)

    def default_output_dir(self) -> Optional[Path]:
        if not self.petition:
            return None
        klasor = self.petition.parent
        cikti = klasor / EKLE_CIKTI_ADI
        return _plat_dosya.yedek_cikti_klasoru(klasor) if _plat_dosya.cikti_klasoru_uzun_mu(cikti) else cikti

    def _cikti_denetle(self, alt_yol: int = _plat_dosya.EN_KISA_ALT_YOL) -> None:
        """Çıktı klasörüne ``alt_yol`` karakterlik dosya sığmıyorsa (Windows) anlaşılır iletiyle durur."""
        if self.output_dir is not None and _plat_dosya.cikti_klasoru_uzun_mu(self.output_dir, alt_yol):
            raise ValueError(
                f"Çıktı klasörünün yolu çok uzun (bu dava için en çok {_plat_dosya.EN_UZUN_YOL - alt_yol} "
                "karakter olabilir). Daha kısa bir çıktı klasörü seçin.")

    def _cikti_alt_yolu(self, mode: ExportMode) -> int:
        """Bu dışa aktarmanın çıktı klasörü altında yazacağı en uzun yol (baştaki ayraç dahil)."""
        yedek = len(".pdf.tmp.eski")          # yeniden aktarımda önceki çıktının geçici yedeği
        alt = [_plat_dosya.EN_KISA_ALT_YOL, len("/Dilekce_Ekleri") + yedek]
        ayri = len("/UYAP_Ekler") if mode in (ExportMode.SEPARATE_FOLDER, ExportMode.BOTH) else 0
        if ayri or mode == ExportMode.UYAP_PACKED:
            for a in (self.analysis.annexes if self.analysis else []):
                on = f"/{a.annex_number}_EK-{a.annex_number}_" if not ayri else f"/EK-{a.annex_number:02d}_"
                alt.append(ayri + len(on) + len(slugify(a.title)) + yedek)
        if self.add_table or self.added_annex_numbers:
            okunan = self.okunacak_dilekce()
            alt.append(1 + len(f"{okunan.stem}_guncel{okunan.suffix}"))
        return max(alt)

    def okunacak_dilekce(self) -> Optional[Path]:
        """Dilekçenin OKUNACAĞI dosya. ``self.petition`` hep özgün yoldur (dava kimliği, onay, görünen ad);
        yol Windows sınırını aşıyorsa (260+) içerik çalışma klasöründeki kısa adlı kopyadan okunur."""
        if self.petition is None or self.output_dir is None or not _plat_dosya.uzun_mu(self.petition):
            return self.petition
        try:   # her çağrıda güncellik denetlenir: kullanıcı özgün dilekçeyi değiştirmiş olabilir
            return _plat_dosya.kisa_kopya(self.petition, self.work_dir, en_uzun_ad=50)
        except OSError as exc:
            raise ValueError("Dilekçe açılamadı: dosya yolu çok uzun ve kopyası alınamadı. Dilekçeyi daha kısa "
                             "yollu bir klasöre kopyalayıp yeniden seçin.") from exc

    def _note(self, progress: Optional[ProgressCb], step: str, msg: str) -> None:
        self.logs.append(msg)
        log.info(msg)
        if progress:
            progress(step, msg)

    def _pct(self, step: str, i: int, n: int, detail: str = "",
             cancel: Optional[CancelToken] = None) -> None:
        if self.percent_cb and n > 0:
            self.percent_cb(step, min(1.0, i / n), detail)
        if cancel:
            cancel.check()

    # ----------------------------------------------------------- analiz fazları
    @staticmethod
    def _erisim_denetle(yol: Path, ad: str) -> None:
        """Taşınmış dosya ya da kopmuş ağ klasörü: kütüphane hatası yerine ne yapılacağını söyleyen ileti."""
        if not os.path.exists(_plat_dosya.erisim_yolu(yol)):
            raise ValueError(f"{ad} açılamıyor: “{Path(yol).name}”. Taşınmış, silinmiş ya da adı değişmiş olabilir; "
                             "ağ klasöründeyse bağlantıyı denetleyip yeniden deneyin.")

    def analyze_petition(self, progress: Optional[ProgressCb] = None,
                         cancel: Optional[CancelToken] = None) -> PetitionAnalysis:
        if not self.can_analyze():
            raise ValueError("Önce dilekçeyi ve müvekkil klasörünü seçin.")
        self._erisim_denetle(self.petition, "Dilekçe")
        self._erisim_denetle(self.client_folder, "Ek belgeler klasörü")
        if self.output_dir is None:
            self.output_dir = self.default_output_dir()
        self.reset()
        self._cikti_denetle()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        okunan = self.okunacak_dilekce()
        if self.output_dir == _plat_dosya.yedek_cikti_klasoru(self.petition.parent):
            self.warnings.append(f"Dilekçe klasörünün yolu çok uzun olduğu için çıktılar şuraya yazılacak: "
                                 f"{self.output_dir}")
        self._note(progress, "analyze", "Dilekçe analiz ediliyor")
        self.original_analysis = pipeline.analyze_step(okunan, self.use_llm, **self._numara_kw())
        self._yz_uygula(progress, cancel)
        self.analysis = self.original_analysis
        self.base_petition, self.current_petition = okunan, self.petition
        n = len(self.original_analysis.annexes)
        self._note(progress, "analyze", f"{n} ek tespit edildi")
        if cancel:
            cancel.check()
        return self.original_analysis

    # ------------------------------------------------------------ P1 (S25): numaralandırmayı sürdürme
    def _numara_kw(self) -> dict:
        """Analiz çağrılarına verilen dava ayarları (önceki son ek no + otomatik fark etme cevabı)."""
        return {"onceki_son_ek_no": self.onceki_son_ek_no, "devam_cevabi": self.devam_cevabi}

    def set_onceki_son_ek_no(self, deger) -> bool:
        """Dava ayarı "önceki dilekçenin son ek numarası"nı yazar (yalnız değeri; yeniden analiz ``yeniden_degerlendir``de).
        Dönüş: değer değişti mi. 0'a açıkça dönmek otomatik fark etme sorusunu "Hayır" sayar (kullanıcı kararı)."""
        n = gecerli_onceki_son(deger)
        bekleyen = self.devam_question()   # "ekler EK-k'dan başlıyor" sorusu cevap bekliyor mu
        if n == self.onceki_son_ek_no and not (n == 0 and bekleyen is not None):
            return False
        if n == 0:
            self.devam_cevabi = DEVAM_HAYIR   # açık "0 / yok" = Hayır (eski davranış, tekrar sorulmaz)
        elif bekleyen is not None and n == bekleyen["onerilen_son"]:
            self.devam_cevabi = DEVAM_EVET
        self.onceki_son_ek_no = n
        return True

    def yeniden_degerlendir(self) -> None:
        """Dava ayarı değişince dilekçeyi (yapay zekâsız, kural yoluyla) yeniden analiz eder. Yalnız eşleştirmeden ÖNCE
        çağrılır (eşleştirme varken ekler değişebileceğinden analiz baştan yapılmalıdır)."""
        if self.original_analysis is None or self.petition is None:
            return
        self.original_analysis = self._yeniden_analiz(set(self.include_foreign))
        self.analysis = self.original_analysis

    def devam_question(self) -> Optional[dict]:
        """Ayar 0 iken dilekçe EK-k'dan (k>1) tutarlı başlıyorsa BİR KEZ sorulur: önceki dilekçenin devamı mı? Cevap
        verilmişse (``devam_cevabi``) ya da ayar zaten girilmişse None. Cevaplanmazsa 1..k-1 için atlama uyarısı ve
        yeniden numaralandırma önerisi ÜRETİLMEZ (yanlış numara önerisi riski yok)."""
        a = self.original_analysis
        if a is None or a.devam_adayi_ilk_no is None or self.onceki_son_ek_no or self.devam_cevabi is not None:
            return None
        k = a.devam_adayi_ilk_no
        return {
            "question": devam_soru_metni(k),
            "ilk_no": k,
            "onerilen_son": k - 1,
            "secenekler": [{"deger": DEVAM_EVET, "etiket": f"Evet, son ek no {k - 1} olsun"},
                           {"deger": DEVAM_HAYIR, "etiket": "Hayır"}],
        }

    def apply_devam_answer(self, answer) -> None:
        """answer: True/"evet" -> ayar k-1 olur; False/"hayir" -> eski davranış (atlama uyarısı + öneri); None -> cevap yok.
        Cevap oturumda saklanır ve dilekçe yeniden analiz edilir; aynı dilekçede tekrar sorulmaz."""
        a = self.original_analysis
        if answer is True or answer == DEVAM_EVET:
            if a is None or a.devam_adayi_ilk_no is None:
                return
            self.onceki_son_ek_no = a.devam_adayi_ilk_no - 1
            self.devam_cevabi = DEVAM_EVET
        elif answer is False or answer == DEVAM_HAYIR:
            self.devam_cevabi = DEVAM_HAYIR
        else:
            return
        log.info("Kullanıcı numaralandırma sürdürme sorusunu yanıtladı (%s, önceki son ek no=%d); yeniden analiz ediliyor",
                 self.devam_cevabi, self.onceki_son_ek_no)
        self.yeniden_degerlendir()

    def devam_bilgisi(self) -> str:
        """Kalıcı bilgi şeridi notu (yalnız numaralar): ayar açıkken numaralandırmanın nereden başladığı. Yoksa ''."""
        n = self.onceki_son_ek_no
        if not n:
            return ""
        return (f"Numaralandırma önceki dilekçeden sürüyor: ekler EK-{n + 1}'den başlar; EK-1…EK-{n} atıfları bu "
                "dilekçenin eki sayılmaz (sorulur).")

    def numbering_question(self) -> Optional[dict]:
        a = self.original_analysis
        if a is None or not a.needs_numbering_confirmation:
            return None
        fix = a.proposed_fix
        return {
            "question": Q_NUMBERING_TEXT,
            "report": a.consistency_report,
            "issues": list(a.issues),
            "mapping": dict(fix.mapping) if fix else {},
            "can_apply": bool(fix and not fix.is_noop) and self.petition.suffix.lower() == ".docx",
            "etiket": a.etiket_oneki,
        }

    def delil_ek_question(self) -> Optional[dict]:
        """"Delil N" ile "Ek N" aynı dilekçede: iki ayrı dizi mi, tek dizi mi? Analizden sonra BİR KEZ sorulur; cevap
        verilmişse (``delil_modu``) ya da karışık kullanım yoksa None. Cevaplanmazsa bugünkü davranış sürer
        (Delil ifadeleri aday olarak sorulur)."""
        a = self.original_analysis
        if a is None or not a.delil_ek_birlikte or self.delil_modu is not None:
            return None
        kelime = "Delil"   # dilekçede yalnız "Belge N" yazılıyorsa "Belge" (aday ifadelerinden anlaşılır)
        ilk = {c.lower() for r in a.candidate_references for c in [next((ch for ch in r.raw_text if ch.isalpha()), "")] if c}
        if ilk == {"b"}:
            kelime = "Belge"
        ek_nolari = [x.annex_number for x in a.annexes]
        return {
            "question": delil_ek_soru_metni(a.delil_numaralari, ek_nolari, kelime),
            "delil_numaralari": list(a.delil_numaralari),
            "ek_numaralari": sorted(set(ek_nolari)),
            "secenekler": [{"deger": d, "etiket": e} for d, e in Q_DELIL_EK_SECENEKLERI],
            # "İki ayrı dizi" seçilirse ne olacağı seçimden ÖNCE söylenir (yalnız numaralar)
            "ayri_uyari": delil_ayri_uyari_metni(a.delil_numaralari, ek_nolari, kelime, onceden=True),
        }

    def delil_ayri_uyarisi(self) -> Optional[str]:
        """Cevap "iki ayrı dizi" iken kalıcı uyarı (bilgi şeridi, MCP özeti): Delil belgeleri ek paketine girmez.
        Cevap "tek" ya da yoksa, ya da karışık kullanım yoksa None. Yalnız numaralar içerir (dilekçe metni yok)."""
        a = self.original_analysis
        if a is None or self.delil_modu != DELIL_EK_AYRI or not a.delil_ek_birlikte or not a.delil_numaralari:
            return None
        return delil_ayri_uyari_metni(a.delil_numaralari, [x.annex_number for x in a.annexes])

    def apply_delil_ek_answer(self, answer) -> None:
        """answer: "ayri" (iki ayrı dizi) | "tek" (tek dizi) | başka/None (cevap yok: bugünkü davranış sürer).
        Cevap ``delil_modu``na yazılır (oturumla kaydedilir) ve dilekçe yeniden analiz edilir."""
        cevap = answer if isinstance(answer, str) and answer in DELIL_EK_CEVAPLARI else None
        if cevap is None:
            return
        self.delil_modu = cevap
        log.info("Kullanıcı Delil/Ek numara dizisi sorusunu yanıtladı (%s); yeniden analiz ediliyor", cevap)
        self.original_analysis = self._yeniden_analiz(set(self.include_foreign))
        self.analysis = self.original_analysis

    def foreign_question(self) -> Optional[dict]:
        """Yalnızca şüpheli atıflar sorulur (her delil değil)."""
        from src.parsers.petition_analyzer import foreign_key

        a = self.original_analysis
        if a is None or not a.foreign_references:
            return None
        vi = atif_siniflayici.verdict_index(a.reference_verdicts)
        items = []
        for r in a.foreign_references:
            k = foreign_key(a, r)
            item = {"key": k, "label": f"Ek-{r.annex_number}", "context": r.context}
            item.update(self._yz_alanlari(vi.get((atif_siniflayici.KAYNAK_SUPHELI, tuple(k)))))
            items.append(item)
        return {"question": Q_FOREIGN_TEXT, "items": items, "yz_bilgi": self.yz_bilgisi}

    @staticmethod
    def _yz_alanlari(v) -> dict:
        """Pencere öğesine eklenen yapay zekâ alanları. ``oneri``: True = bu dilekçenin eki, False = değil, None = karar yok."""
        if v is None:
            return {"oneri": None, "yz_karar": "", "gerekce": "", "guven": None}
        return {"oneri": atif_siniflayici.onerilen_dahil(v), "yz_karar": v.karar, "gerekce": v.gerekce,
                "guven": v.guven}

    def _cevaplandi_isaretle(self, sorular: str = "supheli") -> None:
        """Sorulan atıfları "cevaplandı" diye kaydeder ("supheli" = foreign_references, "aday" = candidate_references,
        "hepsi" = ikisi). Madde 2: bu kayıtla numara önerisi yeniden hesaplanır (hayır denen atıf öneriyi artık engellemez)."""
        from src.parsers.petition_analyzer import candidate_key, foreign_key

        a = self.original_analysis
        if a is None:
            return
        if sorular in ("supheli", "hepsi"):
            self.cevaplanan_atiflar |= {tuple(foreign_key(a, r)) for r in a.foreign_references}
        if sorular in ("aday", "hepsi"):
            self.cevaplanan_atiflar |= {tuple(candidate_key(a, r)) for r in a.candidate_references
                                        if not (r.char_start == r.char_end and not r.raw_text)}

    def _oneriyi_yenile(self, analiz: Optional[PetitionAnalysis]) -> None:
        """Numara önerisini (proposed_fix) cevaplanan atıflar düşülerek yeniden hesaplar (yeniden analiz gerekmez)."""
        if analiz is None:
            return
        from src.parsers.petition_analyzer import refresh_numbering_fix

        refresh_numbering_fix(analiz, self.cevaplanan_atiflar)

    def apply_foreign_answer(self, answer, adaylar_da: bool = False) -> None:
        """answer: True/None -> hepsi başka belgenin eki (varsayılan); küme -> bu dilekçenin eki sayılacak anahtarlar.
        ``adaylar_da``: cevap aday (yakalama ağı) sorularını da kapsıyor (MCP tek karar; arayüzde aday sorusu ayrı sorulur)."""
        keys = set(answer) if isinstance(answer, (set, frozenset, list, tuple)) else set()
        self._yz_sayim_yaz(keys, aday=any(len(k) == 2 and k[1] < 0 for k in keys))
        self._cevaplandi_isaretle("hepsi" if adaylar_da else "supheli")
        if not keys:
            self._oneriyi_yenile(self.original_analysis)   # "hayır" cevapları: öneri artık bu atıflarla engellenmez
            return
        self.include_foreign = keys
        log.info("Kullanıcı %d şüpheli atfın bu dilekçenin eki olduğunu belirtti; yeniden analiz ediliyor", len(keys))
        self.original_analysis = self._yeniden_analiz(keys)
        self.analysis = self.original_analysis

    def bekleyen_atif_sorulari(self) -> list[dict]:
        """Henüz CEVAPLANMAMIŞ şüpheli ve aday atıf soruları (``foreign_question`` / ``candidate_question`` öğeleri +
        ``tur``: "supheli" | "aday"). Arayüzdeki sorularla aynı kaynak; cevaplananlar (``cevaplanan_atiflar``) elenir."""
        out: list[dict] = []
        for tur, soru in (("supheli", self.foreign_question()), ("aday", self.candidate_question())):
            if soru is None:
                continue
            for it in soru["items"]:
                if tuple(it["key"]) not in self.cevaplanan_atiflar:
                    out.append({"tur": tur, **it})
        return out

    def apply_atif_cevaplari(self, evet, hayir) -> None:
        """Şüpheli/aday atıflara KISMİ ya da tam cevap (MCP ``atif_cevapla``). ``evet``: bu dilekçenin eki sayılacak
        anahtarlar, ``hayir``: ek sayılmayacaklar. Yalnız cevabı verilenler "cevaplandı" olur; "evet" varsa dilekçe
        ``apply_foreign_answer``/``apply_candidate_answer`` ile aynı yoldan yeniden analiz edilir, yoksa yalnız numara
        önerisi (``_oneriyi_yenile``) cevaplananlar düşülerek yeniden hesaplanır. Tüm sorular tek seferde cevaplanırsa
        sonuç arayüzdeki iki ayrı cevapla aynıdır."""
        evet = {(int(a), int(b)) for a, b in evet}
        hayir = {(int(a), int(b)) for a, b in hayir}
        tum = evet | hayir
        if not tum:
            return
        self._yz_sayim_yaz(evet, aday=any(k[1] < 0 for k in tum), sadece=tum)
        self.cevaplanan_atiflar |= tum
        if not evet:
            self._oneriyi_yenile(self.original_analysis)
            return
        self.include_foreign = set(self.include_foreign) | evet
        log.info("Kullanıcı/istemci %d atfın bu dilekçenin eki olduğunu belirtti (%d atıf ek değil); yeniden analiz ediliyor",
                 len(evet), len(hayir))
        self.original_analysis = self._yeniden_analiz(set(self.include_foreign))
        self.analysis = self.original_analysis

    def candidate_question(self) -> Optional[dict]:
        """K3 yakalama ağı: kural yolunun almadığı ama ek atfına benzeyen ifadeler (işaretsiz = ek sayılmaz).

        Öğeler anahtara göre gruplanır (``Ek 1 ve 2`` tek satır). ``oneri`` (True = yapay zekâ "bu dilekçenin eki" diyor,
        False = demiyor, None = karar yok) / ``yz_karar`` / ``gerekce`` / ``guven`` alanları yerel yapay zekâ
        ön işaretlemesidir (Y3); karar yoksa None/boş gelir ve arayüz bunları isteğe bağlı sayar.
        """
        from src.parsers.petition_analyzer import candidate_key

        a = self.original_analysis
        if a is None or not a.candidate_references:
            return None
        vi = atif_siniflayici.verdict_index(a.reference_verdicts)
        gruplar: dict[tuple[int, int], dict] = {}
        for r in a.candidate_references:
            if r.char_start == r.char_end and not r.raw_text:
                continue   # aralık ortaları ayrı soru değildir
            k = candidate_key(a, r)
            g = gruplar.get(k)
            if g is None:
                gruplar[k] = {"key": k, "numbers": [r.annex_number], "ifade": r.raw_text, "context": r.context}
                gruplar[k].update(self._yz_alanlari(vi.get((atif_siniflayici.KAYNAK_ADAY, tuple(k)))))
            elif r.annex_number not in g["numbers"]:
                g["numbers"].append(r.annex_number)
        items = []
        for g in gruplar.values():
            g["label"] = ", ".join(f"Ek-{n}" for n in g["numbers"])
            items.append(g)
        return ({"question": Q_CANDIDATE_TEXT, "items": items, "yz_bilgi": self.yz_bilgisi} if items else None)

    def apply_candidate_answer(self, answer) -> None:
        """answer: boş/None/True -> hiçbiri ek sayılmaz (varsayılan); küme -> bu dilekçenin eki sayılacak aday anahtarları.
        Onaylananlar mevcut ``include_foreign`` kümesine eklenir ve dilekçe yeniden analiz edilir."""
        keys = set(answer) if isinstance(answer, (set, frozenset, list, tuple)) else set()
        keys = {(int(a), int(b)) for a, b in keys}
        self._yz_sayim_yaz(keys, yalniz_aday=True)
        self._cevaplandi_isaretle("aday")
        if not keys:
            self._oneriyi_yenile(self.original_analysis)
            return
        self.include_foreign = set(self.include_foreign) | keys
        log.info("Kullanıcı %d aday atfın bu dilekçenin eki olduğunu belirtti; yeniden analiz ediliyor", len(keys))
        self.original_analysis = self._yeniden_analiz(set(self.include_foreign))
        self.analysis = self.original_analysis

    # ------------------------------------------------------------ yerel yapay zekâ sınıflayıcı (Y1-Y4)
    def yz_mod(self) -> str:
        """Etkin dilekçe yapay zekâ modu: A | B | C (alan, yoksa ``dilekce_yz_modu`` ayarı)."""
        m = (self.yz_modu or ayarlar.dilekce_yz_modu() or "A").strip().upper()
        return m if m in atif_siniflayici.MODLAR else "A"

    def yz_esigi(self) -> float:
        return float(self.yz_esik if self.yz_esik is not None else ayarlar.dilekce_yz_esik())

    def _yeniden_analiz(self, include: set) -> PetitionAnalysis:
        """Kullanıcı cevabından sonra dilekçeyi yeniden analiz eder; yapay zekâ kararlarını ve (kural bulamadıysa)
        model yedeğiyle belirlenen dilekçe türünü yeni analize taşır. Anahtarlar (paragraf, sıra) değişmez."""
        onceki = self.original_analysis
        yeni = pipeline.analyze_step(self.okunacak_dilekce(), False, include_foreign=set(include),
                                     petition_type_hint=onceki.petition_type if onceki is not None else None,
                                     delil_modu=self.delil_modu, **self._numara_kw())
        return self._yz_isle(yeni, onceki.reference_verdicts if onceki is not None else [])

    def _yz_isle(self, analiz: PetitionAnalysis, kararlar: list) -> PetitionAnalysis:
        """Kararları analize ekler; C modunda eşik üstü "başka belge / atıf değil" kararlı atıfları soru listelerinden çıkarır."""
        if kararlar:
            analiz.reference_verdicts = list(kararlar)
            mod, esik = self._yz_mod_esik
            plan = atif_siniflayici.plan_mode(kararlar, mod, esik)
            atif_siniflayici.soru_listelerini_suz(analiz, plan.cozulen)
        self._oneriyi_yenile(analiz)   # Madde 2: cevaplananlar/sorusuz çözülenler düşülerek numara önerisi
        return analiz

    def _yz_uygula(self, progress: Optional[ProgressCb] = None, cancel: Optional[CancelToken] = None) -> None:
        """Kural analizinden HEMEN sonra (analiz iş parçacığında) sınıflayıcıyı çalıştırır. YALNIZ sorulacak öğe varsa
        ve yapay zekâ açık, mod A değilse çağrı yapılır; süre sınırlıdır (``yz_sure_sn``), her hatada A yolu."""
        a = self.original_analysis
        mod = self.yz_mod()
        self.yz_bilgisi = ""
        if a is None or not self.use_llm or mod == "A":
            return
        esik = self.yz_esigi()
        model = self.yz_model or ayarlar.dilekce_yz_model() or None
        istemci = self.yz_istemci
        from src.parsers import petition_analyzer as pa

        # Y4 model yedeği: tür başlıktan anlaşılamadı ve sonucu türe bağlı bir atıf ("dava dilekçemize Ek-3") var
        if a.petition_type is None and a.foreign_references and pa.petition_type_matters(a.paragraphs):
            tur = atif_siniflayici.dilekce_turu_yz(a.paragraphs, client=istemci, model=model, timeout_s=self.yz_sure_sn)
            if tur:
                log.info("Dilekçe türü başlıktan bulunamadı; yerel yapay zekâ yedeği: %s", tur)
                self.original_analysis = a = pipeline.analyze_step(self.okunacak_dilekce(), False, include_foreign=False,
                                                                   petition_type_hint=tur, delil_modu=self.delil_modu,
                                                                   **self._numara_kw())
        if not atif_siniflayici.soru_var_mi(a):
            return   # çoğu dilekçe: hiç model çağrısı yok
        self._note(progress, "analyze", "Yapay zekâ şüpheli atıfları ön işaretliyor")
        sonuc = atif_siniflayici.classify_references_ex(a, client=istemci, model=model, timeout_s=self.yz_sure_sn)
        if cancel:
            cancel.check()
        if sonuc.mesaj:
            self.yz_bilgisi = sonuc.mesaj
            self.warnings.append(sonuc.mesaj)
            self._note(progress, "analyze", sonuc.mesaj)
        if not sonuc.verdicts:
            return
        self._yz_mod_esik = (mod, esik)
        a.reference_verdicts = list(sonuc.verdicts)
        plan = atif_siniflayici.plan_mode(sonuc.verdicts, mod, esik)
        if plan.onayla:
            # C: eşik üstü "bu dilekçenin eki" kararları onaysız eklenir (numara düzeltmesi HİÇ otomatik uygulanmaz:
            # numara sorusu her zaman sorulur)
            self.include_foreign = set(self.include_foreign) | set(plan.onayla)
            self.original_analysis = self._yeniden_analiz(set(self.include_foreign))
        else:
            atif_siniflayici.soru_listelerini_suz(a, plan.cozulen)
            self._oneriyi_yenile(a)
        self._note(progress, "analyze", f"{len(sonuc.verdicts)} atıf için yapay zekâ önerisi hazır")
        if plan.mod == "C":
            log.info("Yapay zekâ (yalnız sayı): mod=C otomatik kabul=%d otomatik sorulmayan=%d eşik üstü karar=%d",
                     len(plan.onayla), len(plan.cozulen), len(plan.onayla) + len(plan.cozulen))

    def _yz_sayim_yaz(self, kabul: set, aday: bool = False, yalniz_aday: bool = False,
                      sadece: Optional[set] = None) -> None:
        """Avukatın yapay zekâ önerisini değiştirdiği öğe sayısı (öneri / kabul / değiştirilen) yerel günlüğe YALNIZ SAYI
        olarak yazılır. ``kabul``: "bu dilekçenin eki" denen anahtarlar. ``sadece``: verilirse yalnız bu anahtarlar sayılır
        (kısmi cevap: cevaplanmayan öğe "hayır" diye sayılmasın)."""
        a = self.original_analysis
        if a is None or not a.reference_verdicts:
            return

        def sec(items):
            return [(tuple(it["key"]), tuple(it["key"]) in kabul) for it in items
                    if sadece is None or tuple(it["key"]) in sadece]

        if not yalniz_aday:
            q = self.foreign_question()
            if q is not None:
                atif_siniflayici.sayilari_gunlukle(atif_siniflayici.KAYNAK_SUPHELI, sec(q["items"]),
                                                   a.reference_verdicts)
        if yalniz_aday or aday:
            q = self.candidate_question()
            if q is not None:
                atif_siniflayici.sayilari_gunlukle(atif_siniflayici.KAYNAK_ADAY, sec(q["items"]),
                                                   a.reference_verdicts)

    def suggestion_question(self) -> Optional[dict]:
        a = self.original_analysis
        if a is None or a.annexes or not a.suggested_annexes:
            return None
        return {"question": Q_SUGGEST_TEXT, "annexes": list(a.suggested_annexes)}

    def accept_suggestions(self) -> None:
        from src.parsers.petition_analyzer import promote_suggestions

        self.original_analysis = promote_suggestions(self.original_analysis)
        self.analysis = self.original_analysis

    def _dilekce_tablosu_var(self) -> bool:
        """Dilekçede HMK delil tablosu zaten var mı? (KARAR Y4: varsa ikinci tablo eklenmez.)"""
        try:
            return bool(has_evidence_table(self.okunacak_dilekce()))
        except Exception:  # noqa: BLE001
            a = self.original_analysis
            return bool(a.has_evidence_table) if a is not None else False

    def _sonradan_eklenen_ekler(self) -> list[int]:
        """Kullanıcının sonradan eklediği ek numaraları (delil tablosu uyarısı için).

        Çekmeceden 'Yeni Ek' ile eklenenler `added_annex_numbers`'a ve `is_user_added` işaretli
        `PetitionAnnex` olarak analize yazılır; iki kaynağın birleşimi tekrarsız döner.
        """
        numaralar = set(self.added_annex_numbers)
        a = self.analysis if self.analysis is not None else self.original_analysis
        if a is not None:
            numaralar.update(x.annex_number for x in a.annexes if x.is_user_added)
        return sorted(numaralar)

    def table_question(self) -> Optional[dict]:
        a = self.original_analysis
        if a is None:
            return None
        if self._dilekce_tablosu_var():
            return None
        bos = ispat_konusu_bos_ekler(a.annexes)      # S26 / HMK m.194/2: onay penceresi uyarısı
        return {"question": Q_TABLE_TEXT, "annexes": list(a.annexes),
                "can_apply": self.petition.suffix.lower() == ".docx",
                "ispat_bos": bos, "hmk_uyari": hmk_194_2_uyarisi(bos)}

    def hmk_ispat_uyarisi(self) -> str:
        """Kalıcı bilgi şeridi için kısa HMK m.194/2 uyarısı (S26).

        Yalnız tablo eklenmesi onaylandıysa (ya da sonradan ek eklenip tablo yazılacaksa) ve dilekçede tablo yoksa;
        dosya okumaz (şerit her yenilemede çağrılır). Uyarı yoksa ''."""
        a = self.analysis if self.analysis is not None else self.original_analysis
        if a is None or a.has_evidence_table or self.base_petition is None:
            return ""
        if self.base_petition.suffix.lower() != ".docx":
            return ""
        if not (self.add_table or self.added_annex_numbers):
            return ""
        return hmk_194_2_uyarisi(ispat_konusu_bos_ekler(a.annexes), kisa=True)

    # ------------------------------------------------ S27: dilekçeyi birleşik PDF'e ekleme seçeneği
    def _dilekce_kaynagi(self) -> Optional[Path]:
        """Birleşik PDF'e eklenecek dilekçe: varsa numara düzeltmeli/tablolu güncel kopya, yoksa seçilen dosya."""
        kaynak = self.current_petition or self.base_petition or self.petition
        return self.okunacak_dilekce() if kaynak == self.petition else kaynak

    def dilekce_pdf_secenegi(self) -> tuple[bool, str]:
        """"Dilekçeyi başa ekle" seçeneği bu dilekçe ve bilgisayar için kullanılabilir mi? ``(uygun, neden)``.
        Sonuç dilekçe uzantısı başına önbelleğe alınır (kayıt defteri sorgusu her yenilemede yinelenmesin)."""
        kaynak = self.petition
        if kaynak is None:
            return False, "Önce bir dilekçe seçin."
        anahtar = kaynak.suffix.lower()
        if anahtar not in self._pdf_durum:
            self._pdf_durum[anahtar] = dilekce_koprusu.secenek_durumu(kaynak)
        return self._pdf_durum[anahtar]

    def _dilekce_pdf_hazirla(self, progress: Optional[ProgressCb]) -> tuple[Optional[Path], list, list[str]]:
        """Seçenek açıksa dilekçeyi yerelde PDF'e hazırlar: ``(pdf, atıflar, uyarılar)``. Hazırlanamazsa
        ``(None, [], [neden])`` (çıktı dilekçesiz üretilir)."""
        kaynak = self._dilekce_kaynagi()
        if kaynak is None:
            return None, [], []
        uygun, neden = dilekce_koprusu.secenek_durumu(kaynak)
        if not uygun:
            return None, [], [f"Dilekçe çıktıya eklenmedi: {neden}"]
        self._note(progress, "export", "Dilekçe PDF'e hazırlanıyor")
        try:
            pdf = dilekce_koprusu.dilekce_pdf_hazirla(kaynak, self.work_dir)
        except Exception as exc:  # noqa: BLE001 - dönüşüm hatası çıktıyı engellemesin
            log.warning("Dilekçe PDF'e hazırlanamadı (%s)", type(exc).__name__)
            return None, [], [f"Dilekçe çıktıya eklenmedi: {exc}"]
        uyarilar = []
        if pdf != kaynak and word_kopya.yorum_veya_izleme_var(kaynak):
            uyarilar.append("Dilekçe çıktıya son hâliyle, yorumsuz eklendi: dosyadaki yorumlar ve izlenen "
                            "değişikliklerde silinen metinler PDF'te görünmez.")
        return pdf, dilekce_koprusu.atiflari_topla(self.analysis), uyarilar

    def apply_decisions(self, apply_fix: bool, add_table: bool,
                        progress: Optional[ProgressCb] = None,
                        cancel: Optional[CancelToken] = None) -> None:
        """Onay cevaplarını uygular. Tablo enjeksiyonu dışa aktarmada (yeni ekler dahil) yapılır."""
        self.apply_fix, self.add_table = apply_fix, add_table
        self._note(progress, "decide", "Onaylar uygulanıyor")
        okunan = self.okunacak_dilekce()
        if apply_fix:
            self._cikti_denetle(1 + len(f"{okunan.stem}_numara_duzeltilmis{okunan.suffix}"))
        try:
            cur, ana = pipeline.fix_step(okunan, self.original_analysis, self.output_dir,
                                         apply_fix=apply_fix, inject_table=False,
                                         use_llm=self.use_llm,
                                         progress=lambda m: self._note(progress, "decide", m),
                                         include_foreign=self.include_foreign or False,
                                         delil_modu=self.delil_modu, **self._numara_kw())
        except Exception as e:  # noqa: BLE001
            log.exception("Numara düzeltmesi başarısız")
            self._note(progress, "decide", f"Numara düzeltmesi uygulanamadı: {e}")
            cur, ana = okunan, self.original_analysis
        self.base_petition = cur
        self.current_petition = self.petition if cur == okunan else cur
        if ana is not self.original_analysis and self.original_analysis is not None:
            ana = self._yz_isle(ana, self.original_analysis.reference_verdicts)   # yeniden analizde kararlar kaybolmasın
        self.analysis = ana
        if cancel:
            cancel.check()

    def unsupported_summary(self, en_cok: int = 5) -> str:
        """Çekmecedeki bilgi: desteklenmeyen türler + ``okunamayan_uyarilari`` (bilgi şeridiyle aynı cümleler)."""
        parcalar = []
        adlar = [p.name for p in self.unsupported_files]
        if adlar:
            metin = "Okunmayan dosyalar (desteklenmeyen tür): " + ", ".join(adlar[:en_cok])
            if len(adlar) > en_cok:
                metin += f" (+{len(adlar) - en_cok} dosya)"
            parcalar.append(metin)
        parcalar.extend(self.okunamayan_uyarilari())
        return "\n".join(parcalar)

    def okunamayan_uyarilari(self) -> list[str]:
        """Sessizce atlanmaması gereken her şey: okunamayan dosyalar (adı ve nedeniyle) ve yazı tanıma eksikliği.

        Belgelerden her çağrıda yeniden hesaplanır (kayıtlı dava açılınca da görünür)."""
        def sirala(liste: list[str], en_cok: int = 5) -> str:
            return ", ".join(liste[:en_cok]) + (f" +{len(liste) - en_cok} dosya" if len(liste) > en_cok else "")

        kayitlar = indeksleyici.okunamayanlar(self.documents)
        tam = [o for o in kayitlar if not o.kismen]
        kismi = [o for o in kayitlar if o.kismen]
        out: list[str] = []
        if tam:
            nedenler = {o.neden for o in tam}
            if "parolalı" in nedenler:
                oneri = "Parolalı dosyanın parolasız kopyasını klasöre koyup yeniden analiz edin."
            elif nedenler == {"desteklenmeyen tür"}:
                oneri = "Bu dosyaları PDF'e çevirip klasöre koyun ve yeniden analiz edin."
            else:
                oneri = "Dosyanın sağlam bir kopyasını klasöre koyup yeniden analiz edin."
            out.append(f"{len(tam)} dosya okunamadı ve eklere alınmadı: "
                       f"{sirala([f'{o.ad} ({o.neden})' for o in tam])}. {oneri}")
        if kismi:
            out.append(f"Bazı dosyaların bir bölümü okunamadı: {sirala([f'{o.ad} ({o.neden})' for o in kismi])}. "
                       "Özgün dosyalarla karşılaştırın.")
        belge_adlari = {o.ad for o in tam}
        diger = [a for a in self.acilamayanlar if a not in belge_adlari]   # belge olamayan klasör/dosyalar
        if diger:
            out.append(f"Açılamadığı için listeye alınamayan/okunamayan: {sirala(diger)}.")
        taranan = len(indeksleyici.yazisi_okunamayanlar(self.documents))
        if taranan:
            bu = "bu belge" if taranan == 1 else "bu belgeler"
            if indeksleyici.tesseract_available():   # kayıtlı dava, yazı tanıma sonradan kurulmuş
                out.append(f"{taranan} taranmış belgenin yazısı okunmamış, {bu} eklere kendiliğinden bağlanamaz. "
                           "Yeniden analiz edin.")
            else:
                # Mac'te yazı tanıma uygulamanın içindedir; eksikse kopya bozuktur
                nasil = ("EKLE'yi yeniden indirip Uygulamalar klasöründekinin üzerine sürükleyin, "
                         "sonra yeniden analiz edin." if mac_mu() else
                         "Kurmak için EKLE kurulum dosyasını yeniden çalıştırıp Tesseract OCR kutusunu işaretleyin, "
                         "sonra yeniden analiz edin.")
                out.append(f"Yazı tanıma bileşeni (Tesseract) kurulu değil: {taranan} taranmış belgenin yazısı "
                           f"okunamadı, {bu} eklere kendiliğinden bağlanamaz. {nasil}")
        return out

    def duplicate_summary(self, en_cok: int = 3) -> str:
        """Birebir aynı dosya grupları için tek satırlık bilgi metni; yoksa boş."""
        if not self.duplicate_groups:
            return ""
        parcalar = []
        for grup in self.duplicate_groups[:en_cok]:
            adlar = [d.original_name for d in grup]
            if len(adlar) >= 2:
                parcalar.append(" = ".join(adlar))
        if not parcalar:
            return ""
        metin = "Birebir aynı dosyalar: " + "; ".join(parcalar)
        if len(self.duplicate_groups) > en_cok:
            metin += f" (+{len(self.duplicate_groups) - en_cok} grup)"
        return metin

    def warning_summary(self, en_cok: int = 2) -> str:
        """Analiz sırasında oluşan uyarılar için tek satırlık bilgi metni; yoksa boş.

        Ör. hariç tutma sonrası hiç ek belge kalmadıysa (KUSUR-25c) kullanıcı burada uyarılır.
        """
        if not self.warnings:
            return ""
        metin = " ".join(self.warnings[:en_cok])
        if len(self.warnings) > en_cok:
            metin += f" (+{len(self.warnings) - en_cok} uyarı)"
        return metin

    def index_and_match(self, progress: Optional[ProgressCb] = None,
                        cancel: Optional[CancelToken] = None) -> MatchingReport:
        """İndeksleme + eşleştirme (E4: iki iç faza ayrıldı, davranış aynı)."""
        self._index_phase(progress, cancel)
        return self._match_phase(progress, cancel)

    def _index_phase(self, progress: Optional[ProgressCb] = None,
                     cancel: Optional[CancelToken] = None) -> list[ClientDocument]:
        """Müvekkil klasörünü indeksler, belgeleri böler; ``self.documents`` doldurulur."""
        self._invalidate_label_cache()   # yeniden indeksleme: eski alt belge adları geçersiz (D7d)
        self._note(progress, "index", "Ek belgeler okunuyor")
        dislanan = 0

        def haric(yol) -> bool:
            """Hariç tutma + sayaç: 0 belge kalırsa kullanıcı uyarılsın (KUSUR-25c)."""
            nonlocal dislanan
            sonuc = self._cikti_haric_mi(yol)
            if sonuc:
                dislanan += 1
            return sonuc

        self.acilamayanlar = []
        docs = pipeline.index_client_folder(
            self.client_folder, self.work_dir, ocr=self.ocr, sorunlar=self.acilamayanlar,
            progress=lambda i, n, name: self._pct("index", i, n, f"{i}/{n} · {name}", cancel),
            haric=haric)   # EKLE'nin kendi çıktı ağacı indekslenmesin (KUSUR-23)
        if not docs:
            self._erisim_denetle(self.client_folder, "Ek belgeler klasörü")   # tarama sırasında ağ koptu
        if not docs and dislanan:
            # Hiçbir koşulda sessizce 0 belge: dışlamasız listeye DÖNÜLMEZ, ama ileti gösterilir.
            uyari = ("Ek belge bulunamadı: müvekkil klasöründeki tüm dosyalar EKLE'nin çıktı/çalışma "
                     "ağacına ait göründüğü için dışlandı. Çıktı klasörü olarak başka bir klasör seçin.")
            self.warnings.append(uyari)
            self._note(progress, "index", uyari)
        if self._cikti_musteri_klasoru_mu():
            self.warnings.append(
                "Çıktı klasörü müvekkil klasörüyle aynı: önceki çıktı dosyaları karışabilir. "
                "Ayrı bir çıktı klasörü seçmeniz önerilir.")
        docs = self._dilekce_haric(docs)   # dilekçenin kendisi ek listesine/çekmeceye girmesin
        self._eski_bicim_bildir(docs)
        try:   # okunmayan dosyalar yalnız bilgi amaçlı; liste çıkarılamazsa akış bozulmasın
            self.unsupported_files = find_unsupported_files(self.client_folder)
        except Exception:   # noqa: BLE001
            log.warning("Desteklenmeyen dosyalar listelenemedi", exc_info=True)
            self.unsupported_files = []
        try:   # kopya grupları da yalnız bilgi amaçlı (indeksleme sonrası, bölmeden önce)
            self.duplicate_groups = find_duplicate_groups(docs)
        except Exception:   # noqa: BLE001
            log.warning("Kopya dosya grupları çıkarılamadı", exc_info=True)
            self.duplicate_groups = []
        if cancel:
            cancel.check()
        self._note(progress, "split", "Birden çok belge içeren dosyalar ayrılıyor")
        docs = pipeline.segment_all(
            docs, use_llm=self.use_llm,
            progress=lambda i, n, name: self._pct("split", i, n, f"{i}/{n} · {name}", cancel))
        self.documents = docs
        if cancel:
            cancel.check()
        return docs

    def _eski_bicim_bildir(self, docs: list[ClientDocument]) -> None:
        """Word belgesi ekleri (.docx/.doc/.odt/.rtf): düz metne düşülenler ve yorumsuz/son hâliyle girenler
        bildirilir (okunamayanlar ``okunamayan_uyarilari``'nda)."""
        def adlar(liste: list[str]) -> str:
            return ", ".join(liste[:3]) + (f" (+{len(liste) - 3} dosya)" if len(liste) > 3 else "")

        duz = [d.original_name for d in docs if DUZ_METIN_NOTU in d.errors]
        if duz:
            uyari = (f"Biçimi korunamadığı için düz metin olarak alınan belgeler: {adlar(duz)}. "
                     "Göndermeden önce özgün dosyalarla karşılaştırın.")
            if not (legacy_petition.word_available() or legacy_petition.find_soffice()):
                uyari += " Görünümün korunması için bu bilgisayarda Microsoft Word ya da LibreOffice gerekir."
            self.warnings.append(uyari)
        yorumlu = [d.original_name for d in docs
                   if d.file_type in GORUNUMLU_BICIMLER and d.page_count and DUZ_METIN_NOTU not in d.errors
                   and word_kopya.yorum_veya_izleme_var(_plat_dosya.erisim_yolu(d.path))]
        if yorumlu:
            self.warnings.append("Yorum veya izlenen değişiklik içeren Word belgeleri çıktıya son hâliyle, "
                                 f"yorumsuz girer: {adlar(yorumlu)}.")

    def _dilekce_haric(self, docs: list[ClientDocument]) -> list[ClientDocument]:
        """Dilekçenin kendisini ek belgeleri listesinden çıkarır (3.6 gözlemi).

        Dilekçe müvekkil klasörünün içindeyse indekslenip Açıkta Kalan Belgeler çekmecesinde
        görünmemeli. Karşılaştırma çözümlenmiş mutlak yol üzerinden yapılır: aynı adlı başka
        klasördeki dosyalar etkilenmez, dilekçe klasör dışındaysa liste değişmez.
        """
        if not self.petition:
            return docs
        anahtar = _yol_anahtari(self.petition)
        kalan = [d for d in docs if _yol_anahtari(_plat_dosya.asil_yol(d.path)) != anahtar]
        if len(kalan) != len(docs):
            log.info("Dilekçenin kendisi ek listesinden çıkarıldı: %s", self.petition)
        return kalan

    def _cikti_haric_mi(self, yol) -> bool:
        """EKLE'nin kendi çıktı ağacındaki bir yol mu? (indekslemede atlanır — KUSUR-23)

        Varsayılan çıktı (`dilekçe klasörü\\EKLE_Cikti`) müvekkil klasörünün içinde kalabildiği
        için önceki oturumun çıktı PDF'leri (``EKLE_Cikti\\_calisma\\pdf\\...``) bir sonraki
        analizde belge gibi indeksleniyordu. İki kural uygulanır:
        (1) ``output_dir`` / ``work_dir`` çözümlenmiş mutlak yolunun altındaki her şey — AMA yalnız
            o klasör müvekkil klasörünün KESİN İÇİNDE (alt klasör) ise. Çıktı klasörü müvekkil
            klasörüne eşitse ya da onun üstündeyse bu kural UYGULANMAZ: yoksa klasördeki tüm
            belgeler sessizce dışlanıp liste 0 belgeye düşüyordu (KUSUR-25).
        (2) yolun müvekkil klasörüne GÖRELİ parçalarından biri TAM ``EKLE_Cikti`` olan alt ağaç
            (başka oturumdan kalma). Mutlak yolun üst klasör adları sayılmaz: ``.../EKLE_Cikti/dava``
            gibi bir üst bileşen belgeleri dışlamaz (KUSUR-25b).
        Karşılaştırma ``normcase``/``casefold`` ile büyük-küçük harf duyarsızdır; ad kuralında
        Türkçe I/ı dönüşümü DEĞİL dosya sistemi katlaması kullanılır ("EKLE_CIKTI" de eşleşir).
        Benzer adlı klasörler (`EKLE_Cikti_eski_belgeler`) ve klasördeki diğer belgeler etkilenmez.
        """
        try:
            p = Path(yol)
        except TypeError:
            return False
        if any(par.casefold() == EKLE_CIKTI_ADI.casefold() for par in self._goreli_parcalar(p)):
            return True
        anahtar = _yol_anahtari(p)
        if self._cikti_musteri_klasoru_mu() and self._kendi_cikti_dosyasi_mi(p):
            return True   # KUSUR-27: çıktı = müvekkil klasörü → önceki çıktının bilinen kalıpları
        kokler = [self.output_dir]
        if self.output_dir is not None:
            kokler.append(self.work_dir)
        for kok in kokler:
            if kok is None:
                continue
            if not self._kesin_icinde(kok):
                continue   # çıktı/çalışma klasörü müvekkil klasörünün içinde değil: kural (1) yok
            kok_anahtar = _yol_anahtari(kok)
            if anahtar == kok_anahtar or anahtar.startswith(kok_anahtar + os.sep):
                return True
        return False

    def _cikti_musteri_klasoru_mu(self) -> bool:
        """Çıktı klasörü müvekkil klasörünün KENDİSİ mi? (KUSUR-27)"""
        if self.output_dir is None or self.client_folder is None:
            return False
        return _yol_anahtari(self.output_dir) == _yol_anahtari(self.client_folder)

    def _kendi_cikti_dosyasi_mi(self, yol: Path) -> bool:
        """Çıktı = müvekkil klasörü iken EKLE'nin bilinen çıktı kalıplarından biri mi?

        ``UYAP_Ekler`` alt ağacı, birleşik PDF (``Dilekce_Ekleri.pdf``), güncellenmiş dilekçe
        (``<dilekçe>_guncel.<uzantı>``), UYAP paketi dosyaları (``<n>_EK-...pdf``, EKLE işaretli) ve dilekçenin
        ayrı PDF kopyası; yalnız klasörün kök düzeyinde aranır, diğer belgeler etkilenmez.
        """
        alanlar = ExportConfig.model_fields
        altklasor = alanlar["separate_subdir"].default
        birlesik = alanlar["merged_filename"].default
        parcalar = self._goreli_parcalar(yol)
        if not parcalar:
            return False
        ilk = parcalar[0].casefold()
        if len(parcalar) > 1:
            return ilk == altklasor.casefold()
        ad = parcalar[0].casefold()
        if ad == birlesik.casefold():
            return True
        # 12.11: UYAP paketi alt klasörsüz, doğrudan çıktı klasörüne yazılır: "<n>_...pdf" (EKLE işaretli) ve
        # dilekçenin ayrı PDF kopyası; ikisi de müvekkil belgesi gibi indekslenmemeli.
        from src.pdf_engine import uyap_packer
        if uyap_packer.paket_cikti_dosyasi_mi(Path(yol)):
            return True
        if self.petition is not None and ad == uyap_packer.dilekce_cikti_adi(self.petition.name).casefold():
            return uyap_packer.isaretli_mi(Path(yol), uyap_packer.ISARET_DILEKCE)
        if self.petition is not None:
            return ad == f"{self.okunacak_dilekce().stem}_guncel{self.petition.suffix}".casefold()
        return False

    def _goreli_parcalar(self, yol: Path) -> tuple[str, ...]:
        """Yolun müvekkil klasörüne GÖRELİ bileşenleri (klasör dışındaysa yalnız dosya adı).

        Ad kuralı (``EKLE_Cikti``) mutlak yolun üst klasörlerine bakmamalı (KUSUR-25b); klasör
        dışındaki bir yolda ise yalnız son bileşen değerlendirilir.
        """
        if self.client_folder is not None:
            try:
                return Path(yol).resolve().relative_to(Path(self.client_folder).resolve()).parts
            except (ValueError, OSError, RuntimeError):
                pass
        return (Path(yol).name,)

    def _kesin_icinde(self, yol) -> bool:
        """``yol`` müvekkil klasörünün KESİN İÇİNDE mi? (eşitlik ya da üst klasör → False)"""
        if self.client_folder is None:
            return False
        try:
            rel = Path(yol).resolve().relative_to(Path(self.client_folder).resolve())
        except (ValueError, OSError, RuntimeError):
            return False
        return bool(rel.parts)

    def _match_phase(self, progress: Optional[ProgressCb] = None,
                     cancel: Optional[CancelToken] = None) -> MatchingReport:
        """``self.documents`` ile ``self.analysis`` eşleştirilir; ``self.matching`` doldurulur."""
        self._note(progress, "match", "Ekler belgelerle eşleştiriliyor")
        arka_plan = bool(self.use_llm and self.background_refine)
        self.matching = pipeline.match_step(self.analysis, self.documents, self.threshold,
                                            self.use_llm and not arka_plan)
        self.refine_pending = arka_plan
        if not self.translate_enabled or not features.yerel_ceviri_etkin():
            self.set_translate_all(False)
        self._note(progress, "match",
                   f"{len(self.matching.matches)} eşleşme, "
                   f"{len(self.matching.unmatched_documents)} açıkta kalan belge")
        if cancel:
            cancel.check()
        if self.use_llm:   # alt belge adları arka planda hesaplanır (arayüz model çağırmaz)
            try:
                self.precompute_labels()
            except Exception:   # noqa: BLE001 — adlandırma akışı bozmamalı
                log.exception("Alt belge adları zenginleştirilemedi")
        return self.matching

    def refine_snapshot(self):
        """Arka plan yapay zekâ aramasının girdisi: (analiz, belgeler, kural sonucu) KOPYALARI; aranacak bir şey yoksa None.

        Kopyalar arayüz iş parçacığında alınır; arka plan işi canlı veriye dokunmaz. Bayrak her durumda kapanır.
        """
        if not self.refine_pending:
            return None
        self.refine_pending = False
        if not (self.use_llm and self.matching and self.analysis and self.documents):
            return None
        if not self.matching.unmatched_annexes:
            return None
        import copy
        return (self.analysis.model_copy(deep=True), copy.deepcopy(self.documents),
                self.matching.model_copy(deep=True), self.threshold)

    @staticmethod
    def run_refine(snapshot) -> list:
        """Arka plan iş parçacığında çalışır: kopyalar üzerinde yapay zekâlı eşleştirme, boş eklere öneriler."""
        from src.ai_local.matcher import llm_fill_empty_annexes
        analysis, docs, report, threshold = snapshot
        return llm_fill_empty_annexes(analysis, docs, report, threshold)

    def run_analysis(self, answer: AnswerCb, progress: Optional[ProgressCb] = None,
                     cancel: Optional[CancelToken] = None) -> MatchingReport:
        """Tüm analiz akışı; sorular ``answer(tür, bağlam) -> bool`` ile yanıtlanır."""
        self.analyze_petition(progress, cancel)
        apply_fix = add_table = False
        q = self.foreign_question()
        if q is not None:
            self.apply_foreign_answer(answer(Q_FOREIGN, q))
        q = self.delil_ek_question()
        if q is not None:
            self.apply_delil_ek_answer(answer(Q_DELIL_EK, q))
        q = self.devam_question()
        if q is not None:
            self.apply_devam_answer(answer(Q_DEVAM, q))
        q = self.candidate_question()
        if q is not None:
            self.apply_candidate_answer(answer(Q_CANDIDATE, q))
        q = self.suggestion_question()
        if q is not None and answer(Q_SUGGEST, q):
            self.accept_suggestions()
        q = self.numbering_question()
        if q is not None:
            apply_fix = bool(answer(Q_NUMBERING, q))
        q = self.table_question()
        if q is not None:
            add_table = bool(answer(Q_TABLE, q))
        self.apply_decisions(apply_fix, add_table, progress, cancel)
        return self.index_and_match(progress, cancel)

    # ------------------------------------------------------------ yardımcılar
    def doc_by_id(self, doc_id: str) -> Optional[ClientDocument]:
        return next((d for d in self.documents if d.id == doc_id), None)

    def segment_of(self, m: MatchResult) -> Optional[DocumentSegment]:
        d = self.doc_by_id(m.document_id)
        if d is None or not m.segment_id:
            return None
        return next((s for s in d.segments if s.id == m.segment_id), None)

    def match_by_id(self, match_id: str) -> Optional[MatchResult]:
        if not self.matching:
            return None
        return next((m for m in self.matching.matches if m.id == match_id), None)

    def file_name(self, m: MatchResult) -> str:
        d = self.doc_by_id(m.document_id)
        return d.original_name if d else "?"

    def page_range(self, m: MatchResult) -> tuple[int, int]:
        """1 tabanlı, kapsayıcı sayfa aralığı."""
        seg = self.segment_of(m)
        if seg is not None:
            return seg.page_range
        d = self.doc_by_id(m.document_id)
        return (1, max(d.page_count if d else 1, 1))

    def language_of(self, m: MatchResult) -> str:
        seg = self.segment_of(m)
        if seg is not None:
            return seg.language
        d = self.doc_by_id(m.document_id)
        return d.language if d else "tr"

    def annex_groups(self) -> list[AnnexGroup]:
        if not self.analysis or not self.matching:
            return []
        groups: dict[int, AnnexGroup] = {}
        for a in self.analysis.annexes:
            groups.setdefault(a.annex_number, AnnexGroup(a.annex_number, a.title, a.evidence_subject,
                                                         is_user_added=a.is_user_added))
        for m in self.matching.matches:
            groups.setdefault(m.annex_number, AnnexGroup(m.annex_number, f"EK-{m.annex_number}", ""))
        for m in sorted(self.matching.matches, key=lambda x: x.order_in_annex):
            groups[m.annex_number].matches.append(m)
        return [groups[k] for k in sorted(groups)]

    def doc_no(self, m: MatchResult) -> int:
        """Belge No.; kapak/devam parçaları ana belgenin numarasını paylaşır."""
        numbers, _ = self.matching.doc_numbers(m.annex_number)
        return numbers.get(m.id, m.order_in_annex)

    def docs_in_annex(self, annex_number: int) -> int:
        return self.matching.doc_numbers(annex_number)[1] or 1

    # ------------------------------------------------------------- düzenlemeler
    def set_status(self, match_id: str, status: MatchStatus) -> None:
        m = self.match_by_id(match_id)
        if m:
            m.status = status

    def set_translate(self, match_id: str, value: bool) -> None:
        m = self.match_by_id(match_id)
        if m:
            m.translate = bool(value) and self.ceviri_izinli(m)

    # ------------------------------------------------------------- çeviri seçimi
    def is_foreign(self, m: MatchResult) -> bool:
        return self.language_of(m).lower() not in ("tr", "")

    def foreign_matches(self) -> list[MatchResult]:
        if not self.matching:
            return []
        return [m for m in self.matching.matches if m.status != MatchStatus.USER_REJECTED and self.is_foreign(m)]

    def foreign_with_translation(self) -> list[MatchResult]:
        """Türkçe çevirisi hazır (yerel ya da istemci) yabancı belgeler."""
        return [m for m in self.foreign_matches() if m.id in self.translations and self.ceviri_izinli(m)]

    def foreign_without_translation(self) -> list[MatchResult]:
        """Kullanılabilir çevirisi OLMAYAN yabancı belgeler (bayrak kapalıyken orijinal haliyle eklenecekler)."""
        hazir = {m.id for m in self.foreign_with_translation()}
        return [m for m in self.foreign_matches() if m.id not in hazir]

    def ceviri_izinli(self, m: MatchResult) -> bool:
        """Bu eşleşmede çeviri kullanılabilir mi? Yerel çeviri açıksa her zaman; askıdayken yalnız
        istemci (MCP) çevirisi hazırsa (src/features.py)."""
        if features.yerel_ceviri_etkin():
            return True
        return features.istemci_cevirisi_mi(self.translations.get(m.id))

    def ceviri_bayraklarini_uyumla(self) -> int:
        """Yerel çeviri askıdayken, geçerli (istemci) çevirisi olmayan eşleşmelerin çeviri işaretini kapatır
        (eski kayıtlı oturumlar ``translate=True`` ile gelebilir). Kapatılan eşleşme sayısını döndürür;
        bayrak açıkken hiçbir şeye dokunmaz."""
        if features.yerel_ceviri_etkin() or not self.matching:
            return 0
        kapatilan = 0
        for m in self.matching.matches:
            if m.translate and not self.ceviri_izinli(m):
                m.translate = False
                kapatilan += 1
        return kapatilan

    def istemci_cevirisi_ekle(self, hedefler: list[MatchResult], metin: str) -> TranslationResult:
        """İstemci (MCP) üretimi Türkçe çeviri metnini, ``hedefler`` eşleşmelerine çeviri olarak bağlar.

        LLM ÇAĞRILMAZ: ``translate_segment(hazir_ceviri=...)`` metni çeviri PDF'ine yazar; sonuç
        ``model=features.ISTEMCI_MODEL`` ile işaretlenir ve yerel çeviri askıdayken de kullanılır.
        Hedeflerin hepsi aynı (belge, alt belge) parçasına ait olmalıdır."""
        from src.pdf_engine import translator_stamper as ts

        if not hedefler:
            raise ValueError("Çevirinin bağlanacağı eşleşme yok.")
        ilk = hedefler[0]
        d = self.doc_by_id(ilk.document_id)
        if d is None:
            raise ValueError("Belge bulunamadı.")
        a, b = self.page_range(ilk)
        self._cikti_denetle(len("/_calisma/ceviriler/ceviri_") + 12 + 1 + 12 + len("_9999-9999.pdf"))
        pdf = ensure_pdf(d, self.work_dir)
        dil = self.language_of(ilk) or d.language or "und"
        sonuc = ts.translate_segment(
            pdf, a - 1, b - 1, d.id, ilk.segment_id, dil, self.work_dir / "ceviriler",
            hazir_ceviri=metin, hazir_model=features.ISTEMCI_MODEL, source_label=d.original_name)
        for m in hedefler:
            self.translations[m.id] = sonuc
            m.translate = True
        return sonuc

    def istemci_cevirisi_sil(self, hedefler: list[MatchResult]) -> list[str]:
        """İstemci (MCP) üretimi çeviriyi eşleşmelerden kaldırır; BAŞKA çeviriye DOKUNMAZ.

        Yalnız ``model=features.ISTEMCI_MODEL`` olan kayıtlar silinir (yerel çeviri korunur);
        kaldırılan eşleşme kimliklerini döndürür. Yerel çeviri askıdayken çeviri işareti de
        kapatılır (aksi hâlde çıktı, artık var olmayan bir çeviriyi beklerdi). ``set_client_translation``
        ile simetriktir: geri alma yığınına YAZILMAZ."""
        kaldirilan: list[str] = []
        for m in hedefler:
            if features.istemci_cevirisi_mi(self.translations.get(m.id)):
                self.translations.pop(m.id, None)
                kaldirilan.append(m.id)
                if not features.yerel_ceviri_etkin():
                    m.translate = False
        return kaldirilan

    def set_translate_all(self, value: bool) -> None:
        """"Yabancı belgeler çevrilsin" kutusu: tüm yabancı belgelerin işaretini birlikte değiştirir
        (sonradan belge bazında tek tek değiştirilebilir). Yerel çeviri askıdayken hep kapanır."""
        if not features.yerel_ceviri_etkin():
            value = False
        self.translate_enabled = value
        for m in self.foreign_matches():
            m.translate = value and self.ceviri_izinli(m)
        if not features.yerel_ceviri_etkin():
            self.ceviri_bayraklarini_uyumla()

    def translation_estimate_ex(self) -> tuple[int, int, int, bool]:
        """(çevrilecek belge, sayfa, tahmini dakika, ölçüme dayalı mı). Henüz çevrilmemiş ve işaretli yabancı belgeler.
        Süre bu bilgisayarda ölçülen çeviri hızından (yoksa donanım sınıfı varsayımından) hesaplanır: src/sysinfo.py."""
        todo = [m for m in self.foreign_matches() if m.translate and m.id not in self.translations]
        pages = sum(b - a + 1 for a, b in (self.page_range(m) for m in todo))
        if not pages:
            return len(todo), 0, 0, sysinfo.measured_tokens_per_sec() is not None
        est = sysinfo.estimate_translation(pages)
        return len(todo), pages, est.minutes, est.measured

    def translation_estimate(self) -> tuple[int, int, int]:
        """(çevrilecek belge, sayfa, tahmini dakika)."""
        return self.translation_estimate_ex()[:3]

    def untranslated_foreign(self) -> list[MatchResult]:
        return [m for m in self.foreign_matches() if not m.translate]

    def _renumber(self, annex_number: int) -> None:
        items = sorted((m for m in self.matching.matches if m.annex_number == annex_number),
                       key=lambda x: x.order_in_annex)
        for i, m in enumerate(items, 1):
            m.order_in_annex = i

    def move_match(self, match_id: str, to_annex: int, position: Optional[int] = None) -> None:
        """Eşleşmeyi aynı ek içinde yeniden sıralar ya da başka eke taşır (position: 0 tabanlı)."""
        m = self.match_by_id(match_id)
        if m is None:
            return
        src = m.annex_number
        target = [x for x in sorted(self.matching.matches, key=lambda x: x.order_in_annex)
                  if x.annex_number == to_annex and x.id != m.id]
        pos = len(target) if position is None else max(0, min(position, len(target)))
        target.insert(pos, m)
        m.annex_number = to_annex
        for i, x in enumerate(target, 1):
            x.order_in_annex = i
        if src != to_annex:
            self._renumber(src)

    def next_annex_number(self) -> int:
        nums = [a.annex_number for a in (self.analysis.annexes if self.analysis else [])]
        nums += [m.annex_number for m in (self.matching.matches if self.matching else [])]
        nums.append(self.analysis.onceki_son_ek_no if self.analysis else self.onceki_son_ek_no)   # P1: max(mevcut, N)+1
        return max(nums, default=0) + 1

    def suggest_annex_title(self, u: UnmatchedDocument) -> str:
        d = self.doc_by_id(u.document_id)
        seg = next((s for s in (d.segments if d else []) if s.id == u.segment_id), None)
        if seg is not None:
            return self.segment_label(d, seg)
        if d is not None and d.segments:
            return d.segments[0].doc_type or d.original_name
        return Path(u.filename).stem

    # ------------------------------------------------------- çekmece: alt belgeler
    def segment_label(self, doc: ClientDocument, seg: DocumentSegment) -> str:
        """Alt belgenin kısa adı: tür + ilk tarih (+ başlık satırı), ör. '15.01.2025 tarihli Fatura'.
        Jenerik ad ("Belge", "Metin") üretilmez; tür yoksa belgenin anlamlı ilk satırı kullanılır."""
        title = _meaningful(seg.title) if seg.title != doc.original_name else ""
        dtype = seg.doc_type or ""
        d0 = _doc_date(doc, seg)
        when = d0.strftime("%d.%m.%Y") if d0 else ""
        if dtype:
            name = f"{when} tarihli {dtype}" if when else dtype
            if title and fold_text(dtype) not in fold_text(title):
                name += f" — {title[:50]}"
            return name
        if title:
            return f"{title[:60]}" + (f" ({when})" if when else "")
        return f"{when} tarihli belge" if when else f"Sayfa {seg.page_range[0]}–{seg.page_range[1]}"

    def _invalidate_label_cache(self, doc_ids: Optional[list[str]] = None) -> None:
        """Zenginleştirilmiş ad önbelleğini geçersiz kılar (2.1c / D7d).

        ``doc_ids`` verilmezse önbellek tümüyle boşaltılır (yeniden analiz / yeniden indeksleme); verilirse
        yalnız o belgelerin girdileri silinir (belge bölmesi değiştiğinde eski parçaların adı kullanılmasın)."""
        cache = getattr(self, "_label_ai_cache", None)
        if not isinstance(cache, dict):
            self._label_ai_cache = {}
            return
        if doc_ids is None:
            cache.clear()
            return
        for key in [k for k in cache if isinstance(k, tuple) and k and k[0] in doc_ids]:
            cache.pop(key, None)

    def segment_label_ai(self, doc: ClientDocument, seg: DocumentSegment) -> str:
        """Alt belgenin zenginleştirilmiş adı: YALNIZ önbellekten okunur (2.1c).

        Arayüz iş parçacığı yapay zekâ ÇAĞIRMAZ; adlar arka planda :meth:`precompute_labels` ile
        hesaplanır. Önbellekte yoksa kural tabanlı ``segment_label`` döner, model çağrılmaz."""
        cache = getattr(self, "_label_ai_cache", None)
        if cache is None:
            cache = {}
            self._label_ai_cache = cache
        name = cache.get((doc.id, seg.id))
        return name or self.segment_label(doc, seg)

    def precompute_labels(self, budget_seconds: float = 60.0) -> int:
        """Eşleşen ve açıkta kalan bütün alt belgelerin zenginleştirilmiş adlarını hesaplar (arka plan).

        Adlar ``enrich_many`` ile toplu hesaplanıp ``_label_ai_cache``'e yazılır; arayüz iş parçacığı
        yalnız önbelleği okur. Yapay zekâ kapalıysa 0 döner. Dönen değer: hesaplanıp önbelleğe yazılan
        alt belge sayısı (bütçe dolanlar kural adıyla yazılır)."""
        if not self.use_llm:
            return 0
        cache = getattr(self, "_label_ai_cache", None)
        if cache is None:
            cache = {}
            self._label_ai_cache = cache
        keys: list[tuple[str, str]] = []
        items: list[dict] = []
        for d in self.documents:
            for seg in d.segments:
                key = (d.id, seg.id)
                if key in cache:      # zaten hesaplanmış: model yeniden çağrılmaz
                    continue
                keys.append(key)
                items.append({"doc_type": seg.doc_type or "", "text": self._segment_text(d, seg),
                              "rule_name": self.segment_label(d, seg), "date": _doc_date(d, seg)})
        if not items:
            return 0
        try:
            names = enrich_many(items, budget_seconds=budget_seconds, use_llm=True)
        except Exception:   # noqa: BLE001 — adlandırma hiçbir zaman akışı durdurmamalı
            log.exception("Alt belge adları önceden hesaplanamadı")
            return 0
        for key, item, name in zip(keys, items, names):
            cache[key] = name or item["rule_name"]
        return len(keys)

    @staticmethod
    def _segment_text(doc: ClientDocument, seg: DocumentSegment) -> str:
        """Parçanın ilk 2 sayfasının metni (0 tabanlı, kapsayıcı sayfa aralığı)."""
        pages = sorted((p for p in (doc.pages or [])
                        if seg.page_start <= p.page_index <= seg.page_end), key=lambda p: p.page_index)
        return "\n".join((p.text or "") for p in pages[:2])

    def _matched_segments(self, doc_id: str) -> dict[Optional[str], int]:
        """{segment_id (None: tüm dosya): ek no} — yalnız reddedilmemiş eşleşmeler."""
        out: dict[Optional[str], int] = {}
        d = self.doc_by_id(doc_id)
        base = self.base_segments(d) if d else []
        for m in (self.matching.matches if self.matching else []):
            if m.document_id == doc_id and m.status != MatchStatus.USER_REJECTED:
                out[m.segment_id] = m.annex_number
        return out

    # ---- sayfa bazlı kullanım (özel sayfa aralığı seçilen dosyalar)
    def _active_of(self, doc_id: str) -> list[MatchResult]:
        return [m for m in (self.matching.matches if self.matching else [])
                if m.document_id == doc_id and m.status != MatchStatus.USER_REJECTED]

    def _pages_mode(self, d: ClientDocument) -> bool:
        """Dosyanın yalnız bir sayfa aralığı kullanılıyorsa (özel/sanal parçaya bağlı eşleşme var) çekmece sayfa bazında gösterir."""
        return any(m.segment_id in self._custom_segments for m in self._active_of(d.id))

    def _used_pages(self, d: ClientDocument) -> set[int]:
        used: set[int] = set()
        for m in self._active_of(d.id):
            a, b = self.page_range(m)
            used.update(range(a, b + 1))
        return used

    def _drop_unused_remainders(self, d: ClientDocument) -> None:
        refd = {m.segment_id for m in (self.matching.matches if self.matching else []) if m.document_id == d.id}
        gone = {s.id for s in d.segments if s.id in self._remainder_segments and s.id not in refd}
        if gone:
            d.segments = [s for s in d.segments if s.id not in gone]
            self._custom_segments -= gone
            self._remainder_segments -= gone

    def _rebuild_remainders(self, d: ClientDocument) -> list[DocumentSegment]:
        """Kullanılmayan ardışık sayfa dizileri için "Kalan sayfalar" sanal parçaları (bir eke bağlı olanlar dokunulmaz)."""
        self._drop_unused_remainders(d)
        used = self._used_pages(d)
        out, run = [], []
        for p in range(1, max(d.page_count, 1) + 1):
            if p not in used:
                run.append(p)
            if (p in used or p == max(d.page_count, 1)) and run:
                seg = self._make_custom_segment(d, run[0] - 1, run[-1] - 1, title="Kalan sayfalar", inherit=False)
                d.segments.append(seg)
                self._custom_segments.add(seg.id)
                self._remainder_segments.add(seg.id)
                out.append(seg)
                run = []
        return out

    def base_segments(self, doc: ClientDocument) -> list[DocumentSegment]:
        """Dosyanın bölme sonucu oluşan parçaları (kullanıcının sayfa aralığıyla ürettiği sanal parçalar hariç)."""
        return [s for s in doc.segments if s.id not in self._custom_segments]

    def drawer_entries(self) -> list[dict]:
        """Çekmece ağacı: açıkta parçası olan her dosya ve içindeki belgeler.

        [{"doc", "whole": UnmatchedDocument|None, "parts": [{"seg", "label", "pages", "annex": int|None,
        "unmatched": UnmatchedDocument|None}]}]. Tek parçalı dosyada "parts" boştur. Kısmen eşleşen dosyada
        eşleşmiş parçalar da (hangi eke gittiğiyle) gösterilir ki kullanıcı dosyanın tamamını görsün."""
        if not self.matching:
            return []
        rows: dict[str, dict] = {}
        for u in self.matching.unmatched_documents:
            d = self.doc_by_id(u.document_id)
            if d is None:
                continue
            e = rows.setdefault(d.id, {"doc": d, "whole": None, "parts": [], "_free": {}})
            if u.segment_id is None:
                e["whole"] = u
            else:
                e["_free"][u.segment_id] = u
        out = []
        for e in rows.values():
            d = e["doc"]
            matched = self._matched_segments(d.id)
            if self._pages_mode(d):   # yalnız bir sayfa aralığı kullanılmış: kalan sayfalar + kullanılan aralıklar
                segs = {s.id: s for s in d.segments if s.id in self._custom_segments}
                for sid, u in e["_free"].items():
                    s = segs.get(sid)
                    if s is not None:
                        e["parts"].append({"seg": s, "label": f"Kalan sayfalar ({s.page_range[0]}–{s.page_range[1]})"
                                           if s.page_range[0] != s.page_range[1] else f"Kalan sayfa ({s.page_range[0]})",
                                           "pages": s.page_range, "annex": None, "unmatched": u})
                for m in self._active_of(d.id):
                    s = segs.get(m.segment_id) if m.segment_id else None
                    if s is not None and m.segment_id not in e["_free"]:
                        e["parts"].append({"seg": s, "label": self.segment_label_ai(d, s), "pages": s.page_range,
                                           "annex": m.annex_number, "unmatched": None})
                e["parts"].sort(key=lambda p: p["seg"].page_start)
                e["whole"] = None
            elif len(self.base_segments(d)) > 1:
                for s in sorted(self.base_segments(d), key=lambda s: s.page_start):
                    free = e["_free"].get(s.id)
                    if free is None and e["whole"] is not None:
                        free = UnmatchedDocument(document_id=d.id, segment_id=s.id, filename=d.original_name,
                                                 page_range=s.page_range)
                    e["parts"].append({"seg": s, "label": self.segment_label_ai(d, s), "pages": s.page_range,
                                       "annex": None if free else matched.get(s.id), "unmatched": free})
            del e["_free"]
            out.append(e)
        return sorted(out, key=lambda e: e["doc"].original_name.lower())

    def _refresh_unmatched(self, doc_id: str) -> None:
        """Bir dosyanın bir parçası ek yapıldıktan sonra açıkta kalan satırlarını yeniden kurar."""
        d = self.doc_by_id(doc_id)
        if d is None:
            return
        matched = self._matched_segments(doc_id)
        others = [u for u in self.matching.unmatched_documents if u.document_id != doc_id]
        if self._pages_mode(d):
            segs = self._rebuild_remainders(d)
            self.matching.unmatched_documents = others + [
                UnmatchedDocument(document_id=d.id, segment_id=s.id, filename=d.original_name, page_range=s.page_range)
                for s in segs]
            return
        self._drop_unused_remainders(d)
        if None in matched:
            self.matching.unmatched_documents = others
            return
        base = self.base_segments(d)
        free = [s for s in sorted(base, key=lambda s: s.page_start) if s.id not in matched]
        if (len(free) == len(base) and free) or (not base and not matched):
            rows = [UnmatchedDocument(document_id=d.id, filename=d.original_name, page_range=(1, max(d.page_count, 1)))]
        else:
            rows = [UnmatchedDocument(document_id=d.id, segment_id=s.id, filename=d.original_name,
                                      page_range=s.page_range) for s in free]
        self.matching.unmatched_documents = others + rows

    def unmatched_preview_pages(self, doc_id: str, segment_id: Optional[str]) -> list[PreviewPage]:
        d = self.doc_by_id(doc_id)
        if d is None:
            return []
        pdf = ensure_pdf(d, self.work_dir)
        seg = next((s for s in d.segments if s.id == segment_id), None)
        a, b = (seg.page_start, seg.page_end) if seg else (0, max(d.page_count, 1) - 1)
        name = self.segment_label(d, seg) if seg else d.original_name
        return [PreviewPage(pdf, i, None, f"{d.original_name} — {name} — Sayfa {i + 1}") for i in range(a, b + 1)]

    def add_unmatched_as_annex(self, u: UnmatchedDocument, title: str, subject: str = "") -> PetitionAnnex:
        n = self.next_annex_number()
        annex = PetitionAnnex(annex_number=n, title=title.strip() or f"EK-{n}",
                              evidence_subject=subject.strip(), is_user_added=True,
                              in_evidence_list=False, method=ExtractionMethod.MANUAL)
        self.analysis = self.analysis.model_copy(update={"annexes": [*self.analysis.annexes, annex]})
        seg_lang = "tr"
        d = self.doc_by_id(u.document_id)
        seg = next((s for s in (d.segments if d else []) if s.id == u.segment_id), None)
        seg_lang = seg.language if seg else (d.language if d else "tr")
        m = MatchResult(
            annex_number=n, document_id=u.document_id, segment_id=u.segment_id, confidence=100.0,
            rationale="Kullanıcı tarafından yeni ek olarak eklendi", status=MatchStatus.MANUAL,
            evidence=[MatchEvidence(field="kullanıcı", value="Elle atama", weight=100.0)],
            order_in_annex=1, translate=seg_lang.lower() != "tr" and features.yerel_ceviri_etkin(),
        )
        self.matching.matches.append(m)
        self._refresh_unmatched(u.document_id)   # dosyanın kalan parçaları çekmecede kalır
        self.added_annex_numbers.append(n)
        return annex

    # ------------------------------------------------------ yerine belge seç
    def annex_etiket(self, n: int) -> str:
        """P4: ekin dilekçedeki yabancı/tahkim etiketi ("Exhibit C-1"); olağan "EK-N" ekinde boş."""
        a = next((x for x in (self.analysis.annexes if self.analysis else []) if x.annex_number == n), None)
        return a.etiket if a is not None else ""

    def match_label(self, m: MatchResult) -> str:
        """'EK-3 Belge No. 2' (ekte tek belge varsa 'EK-3')."""
        return stamp_label(m.annex_number, self.doc_no(m), self.docs_in_annex(m.annex_number), PageVariant.SINGLE,
                           self.annex_etiket(m.annex_number))

    def _target_key(self, document_id: str, segment_id: Optional[str]) -> tuple[str, Optional[str]]:
        """Tek parçalı dosyada 'tüm dosya' ile 'tek parça' aynı hedeftir."""
        d = self.doc_by_id(document_id)
        base = self.base_segments(d) if d else []
        if segment_id is None and len(base) == 1:
            return document_id, base[0].id
        return document_id, segment_id

    def _linked_matches(self, document_id: str, segment_id: Optional[str],
                        exclude: tuple[str, ...] = ()) -> list[MatchResult]:
        """Bu belge/parçaya şu an bağlı (reddedilmemiş) eşleşmeler. Dosyanın tamamı bir eke bağlıysa tüm parçaları da bağlıdır."""
        key = self._target_key(document_id, segment_id)
        out = []
        for m in (self.matching.matches if self.matching else []):
            if m.document_id != document_id or m.status == MatchStatus.USER_REJECTED or m.id in exclude:
                continue
            mk = self._target_key(m.document_id, m.segment_id)
            if mk == key or mk[1] is None or key[1] is None:
                out.append(m)
        return out

    def conflicting_annex(self, match_id: str, document_id: str, segment_id: Optional[str] = None,
                          page_range: Optional[tuple[int, int]] = None) -> Optional[int]:
        """Seçilen belge/parça (ya da sayfa aralığı) başka bir ekteyse o ekin numarası (arayüz sorar); yoksa None."""
        info = self.conflict_info(match_id, document_id, segment_id, page_range)
        return info["annex"] if info else None

    def _overlaps(self, match_id: str, document_id: str, a: int, b: int) -> list[tuple[MatchResult, tuple[int, int]]]:
        """Aynı dosyada [a, b] (1 tabanlı) sayfalarıyla çakışan diğer eşleşmeler ve çakışan aralık. Değiştirilen eşleşme
        ve onun parçaları sayılmaz."""
        skip = {match_id} | {m.id for m in self.matching.matches if m.part_of == match_id}
        out = []
        for m in self._active_of(document_id):
            if m.id in skip:
                continue
            ma, mb = self.page_range(m)
            lo, hi = max(a, ma), min(b, mb)
            if lo <= hi:
                out.append((m, (lo, hi)))
        return out

    def conflict_info(self, match_id: str, document_id: str, segment_id: Optional[str] = None,
                      page_range: Optional[tuple[int, int]] = None) -> Optional[dict]:
        """{"annex": int, "pages": (a, b) | None}. Sayfa aralığı seçildiyse çakışan sayfalar da verilir."""
        if not self.matching:
            return None
        if page_range:
            ov = self._overlaps(match_id, document_id, *page_range)
            if not ov:
                return None
            lo = min(r[0] for _, r in ov)
            hi = max(r[1] for _, r in ov)
            return {"annex": ov[0][0].annex_number, "pages": (lo, hi)}
        linked = self._linked_matches(document_id, segment_id, exclude=(match_id,))
        return {"annex": linked[0].annex_number, "pages": None} if linked else None

    def move_question(self, from_annex: int, pages: Optional[tuple[int, int]] = None) -> dict:
        if pages:
            a, b = pages
            what = f"{a}. sayfa" if a == b else f"{a}–{b}. sayfalar"
            text = f"EK-{from_annex}'{style.annex_locative(from_annex)}ki {what} buraya alınsın mı?"
        else:
            text = f"EK-{from_annex}'{style.annex_ablative(from_annex)} alınıp buraya taşınsın mı?"
        return {"question": text, "from_annex": from_annex, "pages": pages}

    def document_tree(self) -> list[dict]:
        """Klasördeki tüm dosyalar: [{"doc", "pages": (1, n), "annex": int|None, "label": str,
        "parts": [{"seg", "label", "pages", "annex"}]}]. Tek parçalı dosyada "parts" boştur; "annex": bağlı olduğu ek."""
        out = []
        for d in sorted(self.documents, key=lambda x: x.original_name.lower()):
            if self.is_container(d):   # ZIP/EML/MSG kapsayıcısı: yalnız içindeki belgeler listelenir
                continue
            base = sorted(self.base_segments(d), key=lambda s: s.page_start)
            matched = self._matched_segments(d.id)
            whole_annex = matched.get(None)
            entry = {"doc": d, "pages": (1, max(d.page_count, 1)), "label": "", "parts": [], "annex": whole_annex}
            if len(base) > 1:
                for s in base:
                    entry["parts"].append({"seg": s, "label": self.segment_label_ai(d, s), "pages": s.page_range,
                                           "annex": matched.get(s.id) or whole_annex})
            else:
                if base:
                    lab = self.segment_label_ai(d, base[0])
                    entry["label"] = "" if lab.startswith("Sayfa") else lab
                    entry["annex"] = whole_annex or matched.get(base[0].id)
            out.append(entry)
        return out

    def is_container(self, d: ClientDocument) -> bool:
        """Sayfası olmayan ya da içindekiler ayrı belge olarak listelenen kapsayıcı dosya (ZIP, içerikli EML/MSG)."""
        if d.file_type == FileType.ZIP or d.page_count == 0:
            return True
        return d.file_type in (FileType.EML, FileType.MSG) and any(x.parent_id == d.id for x in self.documents)

    @staticmethod
    def _tokens(text: str) -> set[str]:
        return set(re.findall(r"\w{4,}", fold_text(text or "")))

    def replacement_candidates(self, match_id: str, limit: int = CANDIDATE_LIMIT) -> list[dict]:
        """'Bu eke en yakın adaylar': eşleştiricinin bu ek için en yüksek puan verdiği açıkta kalanlar önde,
        sonra diğer açıkta kalanlar, sonra başka eklerdeki belgeler (ek başlığıyla sözcük benzerliğine göre).
        [{"doc", "seg": DocumentSegment|None, "label", "pages", "annex": int|None, "score": 0-100}]"""
        old = self.match_by_id(match_id)
        if old is None or not self.matching:
            return []
        ann = next((a for a in (self.analysis.annexes if self.analysis else [])
                    if a.annex_number == old.annex_number), None)
        atok = self._tokens(f"{ann.title} {ann.evidence_subject}") if ann else set()
        old_key = self._target_key(old.document_id, old.segment_id)
        scored = []
        for e in self.document_tree():
            d = e["doc"]
            units = ([(p["seg"], p["label"], p["pages"], p["annex"]) for p in e["parts"]] if e["parts"]
                     else [(None, e["label"], e["pages"], e["annex"])])
            for seg, label, pages, annex in units:
                seg_id = seg.id if seg else None
                if self._target_key(d.id, seg_id) == old_key:
                    continue
                row = next((u for u in self.matching.unmatched_documents
                            if u.document_id == d.id and u.segment_id in (seg_id, None)), None)
                text = f"{label} {d.original_name} " + (f"{seg.title} {seg.summary}" if seg else "")
                overlap = 100.0 * len(atok & self._tokens(text)) / max(len(atok), 1)
                if row is not None and row.best_candidate_annex == old.annex_number:
                    bucket, score = 2, float(row.best_candidate_score)
                elif row is not None:
                    bucket, score = 1, overlap
                else:
                    bucket, score = 0, overlap
                if bucket < 2 and score <= 0:
                    continue
                scored.append(((bucket, score), {"doc": d, "seg": seg, "label": label, "pages": pages,
                                                 "annex": annex, "score": score}))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [x for _, x in scored[:limit]]

    def _snapshot(self, label: str, bolge: str = "agac") -> dict:
        """Motorun geri alma için anlık görüntüsü. `bolge`: adımın ETKİ BÖLGESİ.

        SIRA3I I2: bölge ("agac" | "cekmece") arayüz durumudur — Pydantic şeması DEĞİŞMEZ,
        yalnız bu iç sözlükte taşınır. Ağaçtan çekmeceye bırakma "cekmece", diğer bütün
        düzenlemeler "agac" bölgesindedir; tek "Geri Al" düğmesi yığının üst bölgesinde görünür.
        """
        return {"label": label, "bolge": bolge,
                "matches": [m.model_copy(deep=True) for m in self.matching.matches],
                "unmatched": [u.model_copy(deep=True) for u in self.matching.unmatched_documents],
                "segments": {d.id: list(d.segments) for d in self.documents},
                "custom": set(self._custom_segments), "remainder": set(self._remainder_segments)}

    def _make_custom_segment(self, d: ClientDocument, a0: int, b0: int, title: str = "Seçilen sayfalar",
                             inherit: bool = True) -> DocumentSegment:
        """Kullanıcının seçtiği sayfa aralığı (0 tabanlı, kapsayıcı) için sanal parça; aralığı kapsayan parçanın
        türü/dili/tarihleri devralınır."""
        host = next((s for s in self.base_segments(d) if s.page_start <= a0 and b0 <= s.page_end), None) \
            if inherit else None
        return DocumentSegment(
            document_id=d.id, source_file=d.original_name, page_start=a0, page_end=b0,
            doc_type=host.doc_type if host else "", title=title,
            language=host.language if host else d.language,
            detected_dates=list(host.detected_dates) if host else [],
            detected_amounts=list(host.detected_amounts) if host else [],
            split_confidence=100.0, is_virtual=True)

    def replace_match(self, match_id: str, document_id: str, segment_id: Optional[str] = None,
                      page_range: Optional[tuple[int, int]] = None) -> MatchResult:
        """Eşleşmedeki belgeyi, aynı ekte AYNI SIRADA başka bir belge/parça/sayfa aralığıyla değiştirir.

        page_range: 1 tabanlı, kapsayıcı (arayüz biçimi); verilirse dosyada o aralık için sanal bir DocumentSegment
        üretilir (page_start/page_end 0 tabanlı) ve yeni eşleşme ona bağlanır. Belge No., damga ve çeviri dizilimi
        ekteki sıradan türediği için korunur. Seçilen belge başka bir ekteyse oradaki eşleşme kaldırılır (arayüz önce
        sorar: conflicting_annex). Çıkarılan eski belge başka eşleşmesi yoksa çekmeceye döner. Geri alınabilir."""
        old = self.match_by_id(match_id)
        d = self.doc_by_id(document_id)
        if old is None or d is None or not self.matching:
            raise ValueError("Değiştirilecek eşleşme ya da seçilen belge bulunamadı.")
        if self.is_container(d):
            raise ValueError("Bu bir kapsayıcı dosya; içindeki belgelerden birini seçin.")
        if segment_id is not None and not any(s.id == segment_id for s in d.segments):
            raise ValueError("Seçilen parça bu dosyada yok.")
        if page_range is not None:
            a, b = page_range
            if not (1 <= a <= b <= max(d.page_count, 1)):
                raise ValueError(f"Sayfa aralığı geçersiz: {a}–{b} (dosya {max(d.page_count, 1)} sayfa).")
        elif self._target_key(document_id, segment_id) == self._target_key(old.document_id, old.segment_id):
            raise ValueError("Seçilen belge zaten bu eşleşmedeki belge.")

        label = f"{self.match_label(old)} değiştirildi"
        old_file = self.file_name(old)
        snap = self._snapshot(label)
        parts = [m for m in self.matching.matches if m.part_of == old.id]   # kapak/devam parçaları birlikte çıkar
        affected = {old.annex_number}
        touched_docs = {old.document_id, document_id}
        if page_range is not None:
            a, b = page_range
            overlaps = self._overlaps(old.id, document_id, a, b)
            linked: list[MatchResult] = []
            for m, _ in overlaps:       # çakışan eşleşme: tamamen kapsanıyorsa kalkar, kısmen ise kalan sayfaları ekte kalır
                ma, mb = self.page_range(m)
                affected.add(m.annex_number)
                pieces = ([(ma, min(mb, a - 1))] if ma <= a - 1 else []) + ([(max(ma, b + 1), mb)] if b + 1 <= mb else [])
                if not pieces:
                    self.matching.matches.remove(m)
                    continue
                segs = []
                for lo, hi in pieces:
                    s = self._make_custom_segment(d, lo - 1, hi - 1, title="Kalan sayfalar")
                    d.segments.append(s)
                    self._custom_segments.add(s.id)
                    segs.append(s)
                m.segment_id = segs[0].id
                if len(segs) > 1:
                    extra = m.model_copy(deep=True, update={"id": uuid4().hex, "segment_id": segs[1].id, "part_of": None})
                    self.matching.matches.insert(self.matching.matches.index(m) + 1, extra)
            seg = self._make_custom_segment(d, a - 1, b - 1)
            d.segments.append(seg)
            self._custom_segments.add(seg.id)
            segment_id = seg.id
        else:
            linked = self._linked_matches(document_id, segment_id, exclude=(old.id,))

        for m in linked + parts:     # başka ekten taşıma + eski belgenin parçaları: eşleşme kalkar
            if m in self.matching.matches:
                self.matching.matches.remove(m)
            affected.add(m.annex_number)
            touched_docs.add(m.document_id)
        new = MatchResult(
            annex_number=old.annex_number, document_id=document_id, segment_id=segment_id, confidence=100.0,
            rationale=f"Kullanıcı tarafından seçildi (yerine: {old_file})", status=MatchStatus.MANUAL,
            evidence=[MatchEvidence(field="kullanıcı", value="Elle seçim", weight=100.0)],
            order_in_annex=old.order_in_annex)
        new.translate = self.is_foreign(new) and self.translate_enabled and features.yerel_ceviri_etkin()
        idx = self.matching.matches.index(old)
        self.matching.matches[idx] = new
        for n in affected:
            self._renumber(n)
        for doc_id in touched_docs:
            self._refresh_unmatched(doc_id)
        # belge bölmesi değişti: yeni sanal parçaların adı eski önbellekten gelmesin (D7d)
        self._invalidate_label_cache(sorted(touched_docs))
        self._undo_stack.append(snap)
        log.info("%s: %s yerine %s", label, old_file, d.original_name)
        return new

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def undo_depth(self) -> int:
        """Geri alma yığınındaki adım sayısı.

        KUSUR-21d (SIRA3G G3): arayüz durum çubuğu iletisini yalnız YENİ bir işlemde (bırakma)
        yazar; onay/red gibi düzenlemeler yığını büyütmediği için “geri alındı.” iletisi korunur.
        """
        return len(self._undo_stack)

    @property
    def last_replace_label(self) -> str:
        return self._undo_stack[-1]["label"] if self._undo_stack else ""

    @property
    def last_undo_bolge(self) -> str:
        """Son geri alma adımının ETKİ BÖLGESİ ("agac" | "cekmece"); yığın boşsa "".

        SIRA3I I2: pencere tek "Geri Al" düğmesini bu bölgede gösterir. Bölge `_snapshot`
        ile iç sözlükte saklanır; Pydantic şeması değişmez (arayüz durumu).
        """
        if not self._undo_stack:
            return ""
        return str(self._undo_stack[-1].get("bolge", "agac"))

    def undo_last_replace(self) -> Optional[str]:
        """Son 'Yerine Belge Seç' işlemini geri alır; geri alınan işlemin etiketini döner (yoksa None)."""
        if not self._undo_stack or not self.matching:
            return None
        snap = self._undo_stack.pop()
        self.matching.matches = snap["matches"]
        self.matching.unmatched_documents = snap["unmatched"]
        for d in self.documents:
            if d.id in snap["segments"]:
                d.segments = list(snap["segments"][d.id])
        self._custom_segments = set(snap["custom"])
        self._remainder_segments = set(snap["remainder"])
        if "annexes" in snap:   # KUSUR-36: yeni ek yaratan adım ek listesini de geri alır
            self.analysis = self.analysis.model_copy(update={"annexes": snap["annexes"]})
            self.added_annex_numbers = list(snap["added"])
        return snap["label"]

    # -------------------------------------------------------- çeviri + çıktı
    def translate_and_export(self, mode: Optional[ExportMode] = None,
                             progress: Optional[ProgressCb] = None,
                             cancel: Optional[CancelToken] = None,
                             translate_progress: Optional[Callable[[int, int, str], None]] = None
                             ) -> ExportResult:
        self._translate_phase(progress, cancel, translate_progress)
        return self._export_phase(mode, progress, cancel)

    def _translate_phase(self, progress: Optional[ProgressCb] = None,
                         cancel: Optional[CancelToken] = None,
                         translate_progress: Optional[Callable[[int, int, str], None]] = None
                         ) -> None:
        """Çeviri fazı: yabancı belgeleri Türkçeye çevirir (dışa aktarma yapmaz)."""
        if not self.ready:
            raise ValueError("Önce analiz yapın.")
        self._cikti_denetle(len("/_calisma/ceviriler/ceviri_") + 12 + 1 + 12 + len("_9999-9999.pdf"))
        self.output_dir.mkdir(parents=True, exist_ok=True)

        if not features.yerel_ceviri_etkin():
            # Yerel çeviri bu sürümde askıda: hiçbir belge için model çağrılmaz; yalnız orijinal eklenir
            # (istemci/MCP çevirisi hazırsa o kullanılır). Eski oturumlardan gelen işaretler yok sayılır.
            self.ceviri_bayraklarini_uyumla()
            self._pct("translate", 1, 1)
            return

        # Çeviri: yalnızca henüz çevrilmemiş eşleşmeler
        self._note(progress, "translate", "Yabancı dildeki belgeler Türkçeye çevriliyor")
        todo = MatchingReport(
            matches=[m for m in self.matching.matches if m.id not in self.translations],
            threshold=self.matching.threshold)

        def tp(i: int, n: int, msg: str) -> None:
            self._note(progress, "translate", f"({i}/{n}) {msg}")
            self._pct("translate", i - 1, n, f"{i}/{n} · {msg.replace('Çevriliyor: ', '')}")
            if translate_progress:
                translate_progress(i, n, msg)
            if cancel:
                cancel.check()

        new = pipeline.translate_step(todo, self.documents, self.work_dir, self.use_llm, progress=tp)
        self.translations.update(new)
        self._pct("translate", 1, 1)
        if cancel:
            cancel.check()

    def _export_phase(self, mode: Optional[ExportMode] = None,
                      progress: Optional[ProgressCb] = None,
                      cancel: Optional[CancelToken] = None) -> ExportResult:
        """Dışa aktarma fazı: dilekçe tablosu + ek dosyalarının hazırlanması."""
        if not self.ready:
            raise ValueError("Önce analiz yapın.")
        mode = mode or self.export_mode
        out = self.output_dir
        self._cikti_denetle(self._cikti_alt_yolu(mode))
        out.mkdir(parents=True, exist_ok=True)

        # Dilekçe: HMK tablosu (yeni eklenen ekler dahil)
        petition_label = self.petition.name if self.petition else ""
        want_table = self.add_table or (self.added_annex_numbers and
                                        self.base_petition.suffix.lower() == ".docx")
        # KUSUR-11: tablo zaten varsa ikinci tablo eklenmez (KARAR Y4); ama sonradan eklenen
        # (kullanıcı) ekler tabloda yer almaz. Tablo GÜNCELLENMEZ (aşama 2), kullanıcı uyarılır.
        tablo_sonrasi_ekler: list[int] = []
        self.son_ispat_bos = []
        # KARAR Y4: dilekçede delil tablosu ZATEN varsa ikinci tablo eklenmez.
        if (want_table and self.base_petition.suffix.lower() == ".docx"
                and self._dilekce_tablosu_var()):
            tablo_sonrasi_ekler = self._sonradan_eklenen_ekler()
        if (want_table and self.base_petition.suffix.lower() == ".docx"
                and not self._dilekce_tablosu_var()):
            self._note(progress, "export", "Dilekçeye delil tablosu işleniyor")
            self.current_petition = inject_evidence_table(
                self.base_petition, self.analysis.annexes,
                out / f"{self.okunacak_dilekce().stem}_guncel{self.petition.suffix}")
            # S26: tabloya ispat konusu boş satır yazıldıysa uyarı (tablo davranışı değişmez)
            self.son_ispat_bos = ispat_konusu_bos_ekler(self.analysis.annexes)
        if cancel:
            cancel.check()

        self.ceviri_bayraklarini_uyumla()     # yerel çeviri askıdayken eski işaretler yok sayılır
        self.son_dilekce_eklendi, self.son_dilekce_baglanti = False, None
        dilekce_koprusu.sonucu_sifirla()
        pet_pdf, pet_refs, pet_uyari = (self._dilekce_pdf_hazirla(progress) if self.petition_ekle
                                        else (None, [], []))
        self._note(progress, "export", "Ek dosyaları hazırlanıyor")
        try:
            self.plan, self.export_result = pipeline.export_step(
                self.analysis, self.matching, self.documents, self.translations, out, self.work_dir,
                mode, petition_label, cancel=cancel, petition_pdf=pet_pdf, petition_refs=pet_refs)
        finally:
            if pet_pdf is not None and pet_pdf != self._dilekce_kaynagi():
                shutil.rmtree(self.work_dir / "dilekce_pdf", ignore_errors=True)   # geçici dönüşüm kopyası
        self.export_result.warnings.extend(pet_uyari)
        k = dilekce_koprusu.son_sonuc()
        if pet_pdf is not None and k is not None:
            self.son_dilekce_eklendi = True
            self.son_dilekce_baglanti = {"atif": k.toplam, "bulunan": k.bulunan, "bulunamayan": k.bulunamayan,
                                         "hedefsiz": k.hedefsiz, "baglanti": k.baglanti}
        elif pet_pdf is not None and self.export_result.petition_pdf is not None:
            self.son_dilekce_eklendi = True      # 12.11: UYAP paketinde dilekçe ayrı dosya (köprü yok)
        if self.son_ispat_bos:
            self.export_result.warnings.append(hmk_194_2_uyarisi(self.son_ispat_bos))
        if tablo_sonrasi_ekler:
            self.export_result.warnings.append(
                f"Dilekçede delil tablosu zaten var; sonradan eklenen {len(tablo_sonrasi_ekler)} ek "
                "tabloya yazılmadı, elle ekleyin.")
        skipped = self.untranslated_foreign()
        if not features.yerel_ceviri_etkin():
            if skipped:
                self.export_result.warnings.append(features.yabanci_belge_bilgisi(len(skipped)))
            skipped = []
        # D7g: çevirisi zaman aşımına uğrayan (yer tutucuya düşen) belgeler de çevrilmeden eklendi;
        # mevcut "çevrilmeden eklendi" uyarısı artık bu nedeni de gösterir.
        aktif = {m.id for m in self.matching.matches}
        zaman_asimi = sum(1 for mid, tr in self.translations.items()
                          if mid in aktif and ceviri_zaman_asimi(tr)) if features.yerel_ceviri_etkin() else 0
        if skipped or zaman_asimi:
            parcalar: list[str] = []
            if skipped:
                parcalar.append(
                    f"{len(skipped)} yabancı dildeki belge çevrilmeden eklendi (yalnız orijinali). Çeviri isterseniz "
                    "eşleşme listesinde 'Çevir' kutusunu işaretleyip dosyaları yeniden oluşturun.")
            if zaman_asimi:
                parcalar.append(
                    f"{zaman_asimi} belgenin çevirisi zaman aşımına uğradı (yerel model yavaş); bu belgeler "
                    "çevrilmeden eklendi. Bilgisayarı rahatlatıp çeviriyi yeniden deneyebilirsiniz.")
            self.export_result.warnings.append(" ".join(parcalar))
        self._note(progress, "export", "Dışa aktarma tamamlandı")
        return self.export_result

    # --------------------------------------------------------------- önizleme
    def preview_pages(self, match_id: str, stamped: bool) -> list[PreviewPage]:
        m = self.match_by_id(match_id)
        d = self.doc_by_id(m.document_id) if m else None
        if m is None or d is None:
            return []
        pdf = ensure_pdf(d, self.work_dir)
        a, b = self.page_range(m)
        a, b = a - 1, b - 1
        total = self.docs_in_annex(m.annex_number)
        no = self.doc_no(m)
        tr = self.translations.get(m.id) if m.translate else None
        has_tr = tr is not None and tr.pdf_path is not None and Path(tr.pdf_path).exists()
        pages: list[PreviewPage] = []
        if stamped and has_tr:
            import pymupdf
            with pymupdf.open(tr.pdf_path) as t:
                n_tr = len(t)
            lab = stamp_label(m.annex_number, no, total, PageVariant.TRANSLATION, self.annex_etiket(m.annex_number))
            for i in range(n_tr):
                pages.append(PreviewPage(Path(tr.pdf_path), i, lab, f"{lab} — Çeviri {i + 1}/{n_tr}"))
        variant = PageVariant.ORIGINAL if has_tr else PageVariant.SINGLE
        lab = stamp_label(m.annex_number, no, total, variant, self.annex_etiket(m.annex_number))
        for i in range(a, b + 1):
            pages.append(PreviewPage(pdf, i, lab if stamped else None,
                                     f"{lab} — Sayfa {i - a + 1}/{b - a + 1}" if stamped
                                     else f"{d.original_name} — Sayfa {i + 1}"))
        return pages
