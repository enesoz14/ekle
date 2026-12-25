"""Aşama T3 (eşleştirme ve güven) küçük yapay senaryoları + cevap anahtarı.

* 3.1  Her sinyal (tarih, tutar, tutar toplamı, tür, esas/karar no, saat, yazar, alıntı) TEK BAŞINA belirleyici:
       iki ek / iki aday belge; adaylar yalnızca o sinyalde ayrışır, dosya adları nötr ve cevapla ters sıralıdır.
* 3.2  Zor karışıklıklar: aynı tarihli iki belge, aynı türden 6 fatura, iki sözleşme (farklı taraflar), yabancı dilde belge.
* 3.11 Tek başına "belge türü" kanıtı (3+ ekte eşik altı, 1-2 ekte eski davranış).
* 1.12 Alıntı görselleri: aynı bilirkişi raporunun farklı sayfa kesitlerinin görüntüsü dilekçeye gömülür; kesit
       doğru eke gitmeli (Tesseract gerekir).

Her senaryo ``Sc``: dilekçe paragrafları (ya da özel ``builder``), klasör dosyaları (satır listesi -> metinli PDF) ve
beklenen {ek no: {dosya adları}}. Yapay zekâ kullanılmaz; sabit içerik, tohum gerekmez (1.12 görüntüleri belirlenimli
gürültü kullanır). ``evaluate(sc, klasör)`` farkların listesini döndürür (boş = geçti).
"""
from __future__ import annotations

import io
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.sentetik import belgeler as bg  # noqa: E402
from scripts.sentetik.dilekce import write_docx, write_text_pdf  # noqa: E402
from src.ai_local import matcher as mt  # noqa: E402
from src.ai_local.document_splitter import segment_all  # noqa: E402
from src.models.schemas import PetitionAnalysis  # noqa: E402
from src.parsers.client_folder_indexer import index_client_folder  # noqa: E402
from src.parsers.petition_analyzer import analyze_petition, plan_renumbering  # noqa: E402

DEFAULT_ROOT = Path.home() / "EKLE_Ornek" / "T3"


@dataclass
class Sc:
    ad: str
    plan: str
    paras: list[str] = field(default_factory=list)
    docs: dict[str, list[str]] = field(default_factory=dict)      # dosya adı -> satırlar
    exp: dict[int, set[str]] = field(default_factory=dict)        # ek no -> beklenen dosya adları
    unmatched: set[str] = field(default_factory=set)               # çekmecede kalması gerekenler
    no_match: bool = False                                         # hiçbir eşleşme olmamalı
    min_matches: Optional[int] = None                              # eşleşme sayısı en az (eşleşme çifti sorulmaz)
    mutate: Optional[Callable[[PetitionAnalysis], None]] = None    # analizden sonra (ör. alıntı metni ekle)
    builder: Optional[Callable[[Path, Path], Path]] = None         # (kök, klasör) -> dilekçe yolu
    needs: str = ""                                                # "ocr"
    signal: str = ""                                               # kazanan eşleşmelerde bulunması gereken kanıt alanı
    note: str = ""


SCENARIOS: list[Sc] = []


def add(sc: Sc) -> Sc:
    SCENARIOS.append(sc)
    return sc


# ------------------------------------------------------------------------------------------- belge şablonları
def dekont(tarih: str, tutar: str, gonderen: str = "Ali Veli", alici: str = "Ahmet Can",
           aciklama: str = "kira bedeli ödemesi") -> list[str]:
    return ["ÖDEME DEKONTU", f"Tarih: {tarih}", f"Gönderen: {gonderen}", f"Alıcı: {alici}",
            f"Açıklama: {aciklama}", f"Tutar: {tutar} TL"]


def ihtarname(tarih: str, noter: str = "Beyoğlu 12. Noterliği") -> list[str]:
    return [f"{noter.upper()}", "İHTARNAME", f"Tarih: {tarih}", "Keşideci: Ali Veli", "Muhatap: Ahmet Can",
            "Sözleşmeden doğan borcunuzu otuz gün içinde ödemenizi ihtar ederiz."]


def karar(esas: str, karar_no: str, tarih: str = "10.05.2022") -> list[str]:
    return ["T.C.", "İSTANBUL 5. ASLİYE TİCARET MAHKEMESİ", "KARAR", f"Esas No: {esas}", f"Karar No: {karar_no}",
            f"Karar Tarihi: {tarih}", "Davanın kabulüne karar verilmiştir."]


def eposta(tarih: str, saat: str, konu: str = "Ödeme hakkında") -> list[str]:
    return ["Kimden: ali.veli@ornek.com", f"Gönderme Tarihi: {tarih} {saat}", "Kime: ahmet.can@ornek.com",
            f"Konu: {konu}", "", "Sayın Ahmet Bey,", "Ödemeye ilişkin bilgiyi bu e-posta ile iletiyorum.", "Saygılarımızla,"]


def makale(yazar: str, baslik: str = "Deniz Ticaretinde Rehin Hakkı") -> list[str]:
    return [f"{yazar}", f"{baslik.upper()}", "Hukuk Dergisi, Cilt 12, Sayı 3, 2019",
            "Özet: Bu çalışmada rehin hakkının doğumu ve sona ermesi incelenmiştir."]


def fatura(no: str, tarih: str, satici: str, tutar: str, para: str = "TL") -> list[str]:
    return bg.fatura(no, tarih, satici, "Kimya Merkez San. Tic. Ltd. Şti.", "Kostik soda", "10 ton", "—",
                     tutar, para)


def _neutral(n: int) -> list[str]:
    """Dosya adları cevaptan bağımsız ve ters sıralı olsun diye karıştırılır."""
    names = [f"a_{i:03d}.pdf" for i in range(1, n + 1)]
    return names[::-1]


# ------------------------------------------------------------------------------------------- 3.1 tek sinyal
_D1, _D2 = "12.03.2024", "18.05.2024"
add(Sc("t31_tarih", "3.1",
       [f"{_D1} tarihli ödeme dekontu (Ek-1) sunulmuştur.", f"{_D2} tarihli ödeme dekontu (Ek-2) sunulmuştur."],
       {"a_002.pdf": dekont(_D2, "1.000,00"), "a_001.pdf": dekont(_D1, "1.000,00")},
       {1: {"a_001.pdf"}, 2: {"a_002.pdf"}}, signal="tarih"))

add(Sc("t31_tutar", "3.1",
       ["15.000,00 TL tutarındaki ödeme dekontu (Ek-1) sunulmuştur.",
        "27.500,00 TL tutarındaki ödeme dekontu (Ek-2) sunulmuştur."],
       {"a_002.pdf": dekont("01.02.2024", "27.500,00"), "a_001.pdf": dekont("01.02.2024", "15.000,00")},
       {1: {"a_001.pdf"}, 2: {"a_002.pdf"}}, signal="tutar"))

add(Sc("t31_tutar_toplami", "3.1",
       ["Taraflarca kesilen 30.000,00 TL tutarındaki faturalar (Ek-1) sunulmuştur."],
       {"a_003.pdf": fatura("F1", "01.02.2024", "Alfa Kimya A.Ş.", "10.000,00"),
        "a_002.pdf": fatura("F2", "01.02.2024", "Alfa Kimya A.Ş.", "20.000,00"),
        "a_001.pdf": fatura("F3", "01.02.2024", "Alfa Kimya A.Ş.", "7.777,00")},
       {1: {"a_002.pdf", "a_003.pdf"}}, unmatched={"a_001.pdf"}, signal="tutar_toplamı",
       note="iki ayrı belgenin tutarları toplamı atıftaki tutara eşit; üçüncü fatura tutara katkı vermiyor"))

add(Sc("t31_tutar_toplami_ici", "3.1",
       ["Kesilen 30.000,00 TL tutarındaki fatura örnekleri (Ek-1) sunulmuştur."],
       {"a_002.pdf": ["Alfa Kimya A.Ş.", "FATURA ÖRNEKLERİ", "Fatura No: F1 Tutar: 10.000,00 TL",
                      "Fatura No: F2 Tutar: 20.000,00 TL"],
        "a_001.pdf": ["Alfa Kimya A.Ş.", "FATURA ÖRNEKLERİ", "Fatura No: F3 Tutar: 7.777,00 TL",
                      "Fatura No: F4 Tutar: 4.321,00 TL"]},
       {1: {"a_002.pdf"}}, unmatched={"a_001.pdf"}, signal="tutar_toplamı",
       note="aynı belgedeki iki farklı tutarın toplamı atıftaki tutar (_inner_sum)"))

add(Sc("t31_tur", "3.1",
       ["Taraflar arasındaki sözleşme (Ek-1) sunulmuştur.", "Ödeme belgesi olarak dekont (Ek-2) sunulmuştur."],
       {"a_002.pdf": ["KİRA SÖZLEŞMESİ", "Madde 1 - Konu: Taşınmazın kiralanması.", "Madde 2 - Süre: Beş yıl."],
        "a_001.pdf": ["ÖDEME DEKONTU", "Gönderen: Ali Veli", "Açıklama: ödeme"]},
       {1: {"a_002.pdf"}, 2: {"a_001.pdf"}}, signal="belge_türü"))

add(Sc("t31_esas_karar_no", "3.1",
       ["2021/145 E. sayılı mahkeme kararı (Ek-1) sunulmuştur.", "2020/777 E. sayılı mahkeme kararı (Ek-2) sunulmuştur."],
       {"a_002.pdf": karar("2020/777", "2022/88"), "a_001.pdf": karar("2021/145", "2022/90")},
       {1: {"a_001.pdf"}, 2: {"a_002.pdf"}}, signal="esas_karar_no"))

add(Sc("t31_saat", "3.1",
       ["Aynı gün 18:10'da gönderilen e-posta (Ek-1) sunulmuştur.", "Aynı gün 09:45'te gönderilen e-posta (Ek-2) sunulmuştur."],
       {"a_002.pdf": eposta("20.10.2020", "09:45:12"), "a_001.pdf": eposta("20.10.2020", "18:10:03")},
       {1: {"a_001.pdf"}, 2: {"a_002.pdf"}}, signal="saat"))

add(Sc("t31_yazar", "3.1",
       ["Rehin hakkının sona ermesine ilişkin görüş makalede savunulmuştur (Ek-1).",
        "Aynı konudaki karşı görüş başka bir makalede savunulmuştur (Ek-2).", "EKLER",
        "1. Ozan Tok, Rehin Hakkının Sona Ermesi, Hukuk Dergisi, 2019",
        "2. Deniz Örnek, Rehin Hakkının Sona Ermesi, Hukuk Dergisi, 2019"],
       {"a_002.pdf": makale("Deniz Örnek", "Rehin Hakkının Sona Ermesi"),
        "a_001.pdf": makale("Ozan Tok", "Rehin Hakkının Sona Ermesi")},
       {1: {"a_001.pdf"}, 2: {"a_002.pdf"}}, signal="yazar"))


def _quote_mutate(analysis: PetitionAnalysis) -> None:
    q = {1: "çatı kaplamasının montajı esnasında açıkta kalan kısımlardan içeri giren su ve oksijen nedeniyle "
            "paslanma meydana geldiği kanaatine varılmıştır",
         2: "panel vidalaması hakkında görüş üst maddede conta ile ilişkili olduğu için ayrıca belirtilmiştir ve "
            "değerlendirmeye alınmamıştır"}
    for a in analysis.annexes:
        if a.annex_number in q:
            a.quoted_text = q[a.annex_number]


_RAPOR_BASLIK = ["BİLİRKİŞİ RAPORU", "Tarih: 15.06.2022"]
add(Sc("t31_alinti", "3.1",
       ["15.06.2022 tarihli bilirkişi raporunun ilgili kısmı (Ek-1) sunulmuştur.",
        "15.06.2022 tarihli bilirkişi raporunun diğer kısmı (Ek-2) sunulmuştur."],
       {"a_002.pdf": _RAPOR_BASLIK + ["Çatı kaplamasının montajı esnasında açıkta kalan kısımlardan içeri giren su "
                                       "ve oksijen nedeniyle paslanma meydana geldiği kanaatine varılmıştır."],
        "a_001.pdf": _RAPOR_BASLIK + ["Panel vidalaması hakkında görüş üst maddede conta ile ilişkili olduğu için "
                                       "ayrıca belirtilmiştir ve değerlendirmeye alınmamıştır."]},
       {1: {"a_002.pdf"}, 2: {"a_001.pdf"}}, mutate=_quote_mutate, signal="alıntı_benzerliği",
       note="aynı tarih ve tür; yalnız dilekçedeki alıntı (metin parmak izi) ayırır. Alıntı metni OCR'sız verilir"))

# ------------------------------------------------------------------------------------------- 3.2 zor karışıklıklar
add(Sc("t32_ayni_tarih_farkli_belge", "3.2",
       ["12.03.2024 tarihli ihtarname (Ek-1) sunulmuştur.", "12.03.2024 tarihli ödeme dekontu (Ek-2) sunulmuştur."],
       {"a_002.pdf": dekont("12.03.2024", "9.000,00"), "a_001.pdf": ihtarname("12.03.2024")},
       {1: {"a_001.pdf"}, 2: {"a_002.pdf"}}))

add(Sc("t32_ayni_tarih_ayni_tur_tutar", "3.2",
       ["12.03.2024 tarihli 5.000,00 TL tutarındaki ödeme dekontu (Ek-1) sunulmuştur.",
        "12.03.2024 tarihli 8.000,00 TL tutarındaki ödeme dekontu (Ek-2) sunulmuştur."],
       {"a_002.pdf": dekont("12.03.2024", "8.000,00"), "a_001.pdf": dekont("12.03.2024", "5.000,00")},
       {1: {"a_001.pdf"}, 2: {"a_002.pdf"}}))

_FIRMALAR = [("Akdal Denizcilik A.Ş.", "5.764,00"), ("Nümaş Liman İşl. A.Ş.", "12.500,00"),
             ("Altuna Gözetim Ltd. Şti.", "6.418,80"), ("Çamlı Körfez A.Ş.", "3.310,25"),
             ("Nordan Shipping Ltd.", "21.640,00"), ("Anadolu Gübre San. A.Ş.", "9.075,50")]
_fat_paras = [f"{f} tarafından kesilen {t} USD tutarındaki fatura (Ek-{i}) sunulmuştur."
              for i, (f, t) in enumerate(_FIRMALAR, 1)]
_fat_docs = {f"a_{7 - i:03d}.pdf": fatura(f"F{i:04d}", "21.06.2022", f, t, "USD")
             for i, (f, t) in enumerate(_FIRMALAR, 1)}                     # Ek-i -> a_(7-i)
add(Sc("t32_alti_fatura", "3.2", _fat_paras, _fat_docs, {i: {f"a_{7 - i:03d}.pdf"} for i in range(1, 7)}))

add(Sc("t32_iki_sozlesme_farkli_taraf", "3.2",
       ["Merin Pte Ltd ile yapılan satış sözleşmesi (Ek-1) sunulmuştur.",
        "Elvan Maritime Ltd ile yapılan satış sözleşmesi (Ek-2) sunulmuştur."],
       {"a_002.pdf": bg.sozlesme("S-2", "01.03.2022", "Elvan Maritime Ltd", "Kimya Merkez A.Ş.", "Kostik soda satışı",
                                 "11.000 ton"),
        "a_001.pdf": bg.sozlesme("S-1", "01.03.2022", "Merin Pte Ltd", "Kimya Merkez A.Ş.", "Kostik soda satışı",
                                 "11.000 ton")},
       {1: {"a_001.pdf"}, 2: {"a_002.pdf"}}))

add(Sc("t32_yabanci_dil_belge", "3.2",
       ["28.02.2022 tarihli kalite sertifikası (Certificate of Quality) (Ek-1) sunulmuştur."],
       {"a_002.pdf": bg.sertifika("QC-80", "15.05.2022", "NINGBO INSPECTION CO.", "CAUSTIC SODA", "NINGBO", "CLEAR",
                                  "en"),
        "a_001.pdf": bg.sertifika("QC-77", "28.02.2022", "NINGBO INSPECTION CO.", "CAUSTIC SODA", "NINGBO", "CLEAR",
                                  "en")},
       {1: {"a_001.pdf"}}, unmatched={"a_002.pdf"}))

# ------------------------------------------------------------------------------------------- 3.11 tek başına tür
_bare = [f"Fatura (Ek-{i}) sunulmuştur." for i in range(1, 7)]
add(Sc("t311_alti_ek_yalniz_tur", "3.11", _bare,
       {f"a_{i:03d}.pdf": fatura(f"F{i}", f"{i:02d}.02.2024", f"Firma {i} A.Ş.", f"{i}.111,00") for i in range(6, 0, -1)},
       no_match=True, note="altı 'fatura' ekinde yalnız tür tutan aday eşik altında kalmalı (hiçbiri atanmaz)"))
add(Sc("t311_iki_ek_yalniz_tur", "3.11",
       ["Sözleşme (Ek-1) sunulmuştur.", "Fatura (Ek-2) sunulmuştur."],
       {"a_002.pdf": fatura("F1", "01.02.2024", "Alfa A.Ş.", "1.000,00"),
        "a_001.pdf": ["KİRA SÖZLEŞMESİ", "Madde 1 - Konu: Taşınmazın kiralanması.", "Madde 2 - Süre: Beş yıl."]},
       {1: {"a_001.pdf"}, 2: {"a_002.pdf"}}, note="1-2 ekte tür kanıtı eskisi gibi atar"))

# ------------------------------------------------------------------------------------------- 1.12 rapor kesitleri
_RAPOR_SAYFALARI: dict[int, list[str]] = {
    1: ["Rapor kapsamı ve inceleme yöntemi", "Dosyadaki belgeler incelenmiş, yerinde keşif yapılmıştır.",
        "Ölçümler yetkili laboratuvarda tekrarlanmıştır."],
    2: ["Çatı kaplamasının montajı esnasında açıkta kalan kısımlardan içeri giren su",
        "ve oksijen nedeniyle sac yüzeylerde paslanma meydana geldiği görülmüştür.",
        "Bağlantı noktalarındaki kaplama tabakası yer yer kalkmış durumdadır.",
        "Bu durum montaj talimatına aykırı uygulamadan kaynaklanmaktadır.",
        "Yüklenicinin gözetim yükümlülüğünü ihmal ettiği kanaatine varılmıştır."],
    3: ["Teslim tutanaklarının incelenmesi", "Geçici kabul tutanağı taraflarca imzalanmıştır."],
    4: ["Depolama koşulları ve malzeme sevkiyatı", "Malzemeler açık alanda bekletilmiştir."],
    5: ["Panel vidalaması hakkındaki görüş üst maddede belirtilen conta uygulaması ile",
        "ilişkili olduğundan ayrıca bir bedel hesabına konu edilmemiştir.",
        "Vida adedi ile birim fiyat arasındaki fark sözleşme eki listede gösterilmiştir.",
        "Keşif özeti ile metraj cetveli arasında yüzde iki oranında sapma vardır.",
        "Sapmanın nedeni ölçüm toleransları olarak değerlendirilmiştir."],
    6: ["Gecikme süresinin hesabı", "İş programına göre gecikme kırk beş gündür."],
    7: ["Zemin döşemesindeki nemlenme sonucu parke yüzeyinde kabarma oluşmuştur.",
        "Nem ölçümleri yüzde on iki seviyesinin üzerinde değerler vermiştir.",
        "Buhar bariyeri uygulanmadan yapılan şap dökümü kabarmanın sebebidir.",
        "Onarım için zemin kaplamasının tamamen sökülmesi gerekmektedir.",
        "Tahmini onarım süresi yirmi iş günü olarak hesaplanmıştır."],
}
_KESIT = {1: 2, 2: 5, 3: 7}          # ek no -> rapor sayfası


def _rapor_pdf(dst: Path) -> Path:
    from scripts.sentetik.belgeler import render_pages

    pages = []
    for k in range(1, 8):
        pages.append(["BİLİRKİŞİ RAPORU", "Tarih: 15.06.2022   Dosya No: 2021/312 E.", f"Sayfa {k}", ""]
                     + _RAPOR_SAYFALARI[k])
    return render_pages(pages, dst)


def _snippet_png(report_pdf: Path, page_no: int) -> bytes:
    """Rapor sayfasının metin bölümünün görüntüsü (150 dpi, hafif belirlenimli gürültü) — ekran/tarama kesiti."""
    import pymupdf
    from PIL import Image, ImageFilter

    with pymupdf.open(report_pdf) as d:
        pg = d[page_no - 1]
        clip = pymupdf.Rect(50, 70 + 15.95 * 4 - 8, 545, 70 + 15.95 * 4 + 15.95 * (len(_RAPOR_SAYFALARI[page_no]) + 0.3))
        pix = pg.get_pixmap(dpi=150, clip=clip)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    rnd = random.Random(page_no)
    px = img.load()
    for _ in range(img.width * img.height // 60):
        x, y = rnd.randrange(img.width), rnd.randrange(img.height)
        v = rnd.randrange(120, 235)
        px[x, y] = (v, v, v)
    img = img.filter(ImageFilter.GaussianBlur(0.4))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _build_rapor_kesitleri(root: Path, folder: Path) -> Path:
    import pymupdf
    from docx import Document
    from docx.shared import Inches

    full = _rapor_pdf(root / "_rapor_tam.pdf")
    # klasör: ilgili sayfalar ayrı dosyalar (ters sıralı adlarla) + atıf yapılmayan 4. sayfa
    names = {2: "a_004.pdf", 5: "a_003.pdf", 7: "a_002.pdf", 4: "a_001.pdf"}
    for pno, nm in names.items():
        with pymupdf.open(full) as src, pymupdf.open() as out:
            out.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
            out.save(folder / nm)
    doc = Document()
    doc.add_paragraph("Bilirkişi raporunun ilgili kısımları aşağıda gösterilmiştir.")
    for ek, pno in _KESIT.items():
        doc.add_paragraph(f"Raporun {ek}. kesiti:")
        doc.add_picture(io.BytesIO(_snippet_png(full, pno)), width=Inches(6))
        doc.add_paragraph(f"(Bkz. EK-{ek}; 15.06.2022 tarihli Bilirkişi Raporu)")
    p = root / "dilekce.docx"
    doc.save(str(p))
    return p


add(Sc("t112_rapor_kesitleri", "1.12", docs={}, builder=_build_rapor_kesitleri, needs="ocr",
       exp={1: {"a_004.pdf"}, 2: {"a_003.pdf"}, 3: {"a_002.pdf"}}, unmatched={"a_001.pdf"}, signal="alıntı_benzerliği",
       note="aynı rapor, aynı tarih/tür/dosya no; 3 ek yalnızca gömülü görselin içeriğiyle ayrışır"))


# ------------------------------------------------------------------------------------------- çalıştırma
def skip_reason(sc: Sc) -> str:
    if sc.needs == "ocr":
        tess = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
        if not tess.exists():
            return "Tesseract kurulu değil"
    return ""


def run(sc: Sc, d: Path):
    """(analiz, belgeler, eşleştirme raporu) döndürür. Ollama çağrılmaz (use_llm=False)."""
    d = Path(d)
    folder = d / "klasor"
    folder.mkdir(parents=True, exist_ok=True)
    if sc.builder:
        petition = sc.builder(d, folder)
    else:
        for name, lines in sc.docs.items():
            write_text_pdf(lines, folder / name, header=None, footer="")
        petition = write_docx(sc.paras, d / "dilekce.docx")
    docs = index_client_folder(folder, d / "calisma", ocr=False)
    segment_all(docs, use_llm=False)
    analysis = analyze_petition(petition, use_llm=False, ocr_quotes=(sc.needs == "ocr"))
    if sc.mutate:
        sc.mutate(analysis)
    rep = mt.match_annexes(analysis, docs, use_llm=False, numbering=plan_renumbering(analysis))
    return analysis, docs, rep


def evaluate(sc: Sc, d: Path) -> list[str]:
    analysis, docs, rep = run(sc, d)
    names = {x.id: x.original_name for x in docs}
    got: dict[int, set[str]] = {}
    for m in rep.matches:
        got.setdefault(m.annex_number, set()).add(names[m.document_id])
    diffs: list[str] = []
    nums = sorted(a.annex_number for a in analysis.annexes)
    want_nums = sorted(sc.exp) if sc.exp else None
    if want_nums and not set(want_nums) <= set(nums):
        diffs.append(f"dilekçede ek numaraları {nums}, beklenen en az {want_nums}")
    for n, files in sc.exp.items():
        if got.get(n, set()) != files:
            diffs.append(f"EK-{n}: beklenen {sorted(files)}, bulunan {sorted(got.get(n, set()))}")
    for n in got:
        if n not in sc.exp and not sc.no_match and sc.exp:
            diffs.append(f"EK-{n} fazladan eşleşti: {sorted(got[n])}")
    if sc.no_match and rep.matches:
        diffs.append("hiçbir eşleşme beklenirken: " + "; ".join(
            f"EK-{m.annex_number}←{names[m.document_id]} %{m.confidence:.0f}" for m in rep.matches))
    if sc.signal:
        for m in rep.matches:
            if m.annex_number in sc.exp and not any(e.field.startswith(sc.signal) and e.weight > 0 for e in m.evidence):
                diffs.append(f"EK-{m.annex_number} ← {names[m.document_id]}: '{sc.signal}' kanıtı yok "
                             f"(var: {', '.join(e.field for e in m.evidence)})")
    free = {u.filename for u in rep.unmatched_documents}
    for f in sc.unmatched:
        if f not in free:
            diffs.append(f"{f} çekmecede kalmalıydı")
    return diffs


def write_all(root: Path = DEFAULT_ROOT) -> None:
    """Senaryo klasörlerini kalıcı olarak üretir (elle inceleme için)."""
    root.mkdir(parents=True, exist_ok=True)
    for sc in SCENARIOS:
        if skip_reason(sc):
            continue
        run(sc, root / sc.ad)


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_ROOT
    bad = 0
    for sc in SCENARIOS:
        why = skip_reason(sc)
        if why:
            print(f"ATLANDI {sc.ad}: {why}")
            continue
        diffs = evaluate(sc, out / sc.ad)
        bad += bool(diffs)
        print(("KALDI  " if diffs else "geçti  ") + sc.ad + ("  " + " | ".join(diffs) if diffs else ""))
    sys.exit(1 if bad else 0)

