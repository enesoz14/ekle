"""Aşama T1 (dilekçe okuma ve ek atıfları) yapay senaryoları + cevap anahtarı + ölçüm.

Her senaryo: ``Sc(ad, plan_no, build, exp)``. ``build(klasor)`` dilekçeyi (.docx/.pdf/.udf) üretir; ``exp`` beklenen
sonuçtur (``beklenen.json`` olarak yazılır). ``evaluate(sc, klasor)`` farkların listesini döndürür (boş = geçti).
Ollama kullanılmaz (use_llm=False). Tohum sabittir (tarama: seed=7).

CLI: ``python scripts/sentetik/t1_senaryolar.py [kök]``  (varsayılan kök C:\\Users\\<kullanıcı>\\EKLE_Ornek\\T1) -> senaryo
klasörlerini üretir. Ölçüm için ``olc_t1.py``.
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from docx import Document  # noqa: E402
from docx.oxml import OxmlElement  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402

from scripts.sentetik import dilekce as dk  # noqa: E402
from src.parsers import petition_analyzer as pa  # noqa: E402

DEFAULT_ROOT = Path.home() / "EKLE_Ornek" / "T1"
FILL = ("Davacı müvekkil, davalının sözleşmeye aykırı davranışı nedeniyle uğradığı zararın tazminini talep etmekte "
        "olup bu husus dosya kapsamındaki belgelerle sabittir.")


@dataclass
class Sc:
    ad: str
    plan: str                       # senaryo numarası (ör. "1.6")
    build: Callable[[Path], Path]   # klasör -> dilekçe yolu
    exp: dict = field(default_factory=dict)
    needs: str = ""                 # "font" | "ocr"
    custom: Optional[Callable[[Path, Path], list[str]]] = None   # (klasör, dilekçe) -> farklar
    ozel: str = ""                  # custom açıklaması (beklenen.json için)


SCENARIOS: list[Sc] = []


def add(*a, **k) -> Sc:
    sc = Sc(*a, **k)
    SCENARIOS.append(sc)
    return sc


# ------------------------------------------------------------------------------------------- yardımcılar

def docx_paras(paras: list[str]) -> Callable[[Path], Path]:
    return lambda d: dk.write_docx(paras, d / "dilekce.docx")


def skel(body: list[str], tail: Optional[list[str]] = None) -> list[str]:
    return (["17. ASLİYE TİCARET MAHKEMESİ'NE", "DAVACI : KİMYA MERKEZ SAN. VE TİC. LTD. ŞTİ.",
             "DAVALI : MERİN PTE LTD.", "KONU : Beyanlarımızın sunumudur.", "AÇIKLAMALAR"] + body
            + (tail or []) + ["SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
                              "Davacı Vekili Av. Ali Veli"])


def _tracked(par, kind: str, text: str) -> None:
    box = OxmlElement("w:del" if kind == "del" else "w:ins")
    box.set(qn("w:id"), "1")
    box.set(qn("w:author"), "Av")
    r = OxmlElement("w:r")
    t = OxmlElement("w:delText" if kind == "del" else "w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    r.append(t)
    box.append(r)
    par._p.append(box)


def _auto_num(cell) -> None:
    pPr = cell.paragraphs[0]._p.get_or_add_pPr()
    numPr = OxmlElement("w:numPr")
    for tag, val in (("w:ilvl", "0"), ("w:numId", "1")):
        e = OxmlElement(tag)
        e.set(qn("w:val"), val)
        numPr.append(e)
    pPr.append(numPr)


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------- 1.6 atıf biçimleri
_FORMATS = [
    ("ek_buyuk", ["Taraflar arasındaki sözleşme EK 1 ile sunulmuştur."], [1]),
    ("ek_iki_nokta", ["Taraflar arasındaki sözleşme (Ek:1) ile sunulmuştur."], [1]),
    ("ek_no", ["Taraflar arasındaki sözleşme (Ek No: 1) ile sunulmuştur."], [1]),
    ("nolu_apostrof", ["Sözleşme (1 No'lu Ek) ile sabittir."], [1]),
    ("nolu", ["Banka dekontu 3 nolu ek olarak sunulmuştur."], [3]),
    ("numarali", ["Fatura 2 numaralı ek olarak sunulmuştur."], [2]),
    ("ek_de", ["Bu husus Ek-1'de sunulan sözleşmede düzenlenmiştir."], [1]),
    ("bkz_tire", ["Bedel ödenmiştir. (Bkz. – 1; Banka dekontu) Fatura düzenlenmiştir. (Bkz. Ek – 2; Fatura)"], [1, 2]),
    ("aralik_tire", ["Belgeler (Ek 2-5) ile sabittir."], [2, 3, 4, 5]),
    ("aralik_ila", ["Belgeler (Ek 2 ila 5) ile sabittir."], [2, 3, 4, 5]),
    ("aralik_virgul_ve", ["Belgeler (Ek 2, 3 ve 4) ile sabittir."], [2, 3, 4]),
    ("harfli", ["Sözleşme (Ek-A) ve fatura (Ek-B) sunulmuştur."], [1, 2]),
    ("romen", [f"Belge sunulmuştur (Ek-{r})." for r in ("I", "II", "III", "IV", "V", "IX", "X", "XX")],
     [1, 2, 3, 4, 5, 9, 10, 20]),
    ("alt_numara", ["Sözleşme (Ek-1/a) ve eki protokol (Ek-1/b) sunulmuştur."], [1]),
    ("ek_nokta", ["Sözleşme (Ek 1.2) sunulmuştur."], [1]),
    ("tarih_atif_degil", ["Ek 12.03.2024 tarihinde yapılan toplantı tutanağıdır.",
                          "Taraflar Ek 12.03.2024 tarihli protokolü imzalamıştır."], []),
]
for _ad, _paras, _nums in _FORMATS:
    add("t16_" + _ad, "1.6", docx_paras(_paras), {"numbers": _nums})

# ------------------------------------------------------------------------------------------- 1.7 / 1.13 şüpheli
_SUSPECT_BASE = "Davalıya gönderilen ihtarname {x} sunulmuştur."
_FOREIGN = [
    ("tarihli_dilekce", "12.05.2023 tarihli dilekçemize Ek-2 olarak"),
    ("dava_dilekce", "Dava dilekçemize Ek-2 olarak"),
    ("cevap_dilekce", "Cevap dilekçemize Ek-2 olarak"),
    ("istinaf_dilekce", "İstinaf dilekçemize Ek-2 olarak"),
    ("bilirkisi_raporuna", "bilirkişi raporuna Ek-2 olarak"),
    ("bilirkisi_raporunun_eki", "bilirkişi raporunun Ek-2'si olarak"),
    ("karsi_taraf_ekindeki", "karşı tarafın cevap dilekçesi ekindeki Ek-2 olarak"),
    ("mahkeme_kararinin_eki", "mahkeme kararının Ek-2'si olarak"),
    ("tarihli_delil_listesi", "12.05.2023 tarihli delil listemize Ek-2 olarak"),   # plan 1.13 (a)
]
_OWN = [
    ("delil_listemize", "delil listemize Ek-2 olarak"),
    ("isbu_dilekcemize", "işbu dilekçemize Ek-2 olarak"),
    ("nitelemesiz_dilekcemize", "dilekçemize Ek-2 olarak"),
]


def _suspect_paras(x: str) -> list[str]:
    return ["Sözleşme imzalanmıştır (Ek-1).", _SUSPECT_BASE.format(x=x), "Banka dekontu sunulmuştur (Ek-3)."]


for _ad, _x in _FOREIGN:
    add("t17_supheli_" + _ad, "1.13" if "delil" in _ad else "1.7", docx_paras(_suspect_paras(_x)),
        {"numbers": [1, 3], "foreign": [2], "issues": ["skipped_number"],
         "after_foreign": {"numbers": [1, 2, 3], "foreign": [], "issues": []}})
for _ad, _x in _OWN:
    add("t17_kendi_" + _ad, "1.13", docx_paras(_suspect_paras(_x)),
        {"numbers": [1, 2, 3], "foreign": [], "issues": []})

# ------------------------------------------------------------------------------------------- 1.8 listeler
_LONG_ITEM = ("Müvekkilimizin 00100200300400500 numaralı müşteri hesabından Büyükşehir Belediyesi Başkanlığı'nın "
              "banka hesabına 14.05.2012 tarihinde 350.000 TL tutarında yapılan ödemeye ilişkin EFT dekontu ve "
              "banka hesap ekstresi")


def _auto_list(long_item: str) -> Callable[[Path], Path]:
    def build(d: Path) -> Path:
        doc = Document()
        for t in ["Kira sözleşmesi (Ek-1) imzalanmıştır.", "Kira bedeli faturası (Ek-2) kesilmiştir.",
                  "Ödeme EFT dekontu (Ek-3) sunulmuştur.", "EKLER"]:
            doc.add_paragraph(t)
        for t in ["Kira sözleşmesi", "Fatura", long_item]:
            doc.add_paragraph(t, style="List Number")
        doc.add_paragraph("SONUÇ VE İSTEM : kabul")
        doc.save(str(d / "dilekce.docx"))
        return d / "dilekce.docx"
    return build


add("t18_otomatik_liste_uzun_madde", "1.8", _auto_list(_LONG_ITEM),
    {"numbers": [1, 2, 3], "in_list": [1, 2, 3], "issues": []})
add("t18_otomatik_liste_cok_uzun_madde", "1.8", _auto_list(_LONG_ITEM + " " + FILL * 3),
    {"numbers": [1, 2, 3], "in_list": [1, 2], "issues": ["missing_in_list"]})   # > 450 karakter listeyi bitirir
add("t18_deliller_duz_metin", "1.8", docx_paras([
    "Yetki belgesi sunulmuştur (Bkz. Ek-1).", "DELİLLER",
    "Samsun 9. Asliye Hukuk Mahkemesi 2025/77 D.İş sayılı ihtiyati haciz dosyası ve bu dosyada sunulan tüm belgeler ile "
    "dilekçemiz ekinde sunulan ve aşağıdaki tabloda gösterilen deliller, ayrıca müvekkil şirketin ticari defter ve "
    "kayıtları.", "Ayrıca bilirkişi incelemesine, yemine ve sair her türlü yasal delile başvurma hakkımız saklıdır."]),
    {"numbers": [1], "in_list": [], "issues": []})
add("t18_iki_liste_belge_ve_delil", "1.8", docx_paras(skel([
    "Kira sözleşmesi imzalanmıştır (Ek-1).", "İhtarname gönderilmiştir (Ek-2).", "Banka dekontu sunulmuştur (Ek-3)."],
    ["EKLER", "1. Kira sözleşmesi", "2. İhtarname", "3. Banka dekontu"]) +
    ["DELİLLER :", "1. Tanık beyanları", "2. Bilirkişi incelemesi", "3. Yemin", "4. Keşif"]),
    {"numbers": [1, 2, 3], "in_list": [1, 2, 3], "issues": []})
add("t18_bilirkisi_satir_basinda_degil", "1.8", docx_paras(skel([
    "Kira sözleşmesi imzalanmıştır (Ek-1).", "12.06.2023 tarihli bilirkişi raporu dosyadadır (Ek-2)."],
    ["EKLER", "1. Kira sözleşmesi", "2. Dosyaya sunulan 12.06.2023 tarihli bilirkişi raporu ve eklerinin onaylı örnekleri",
     "3. Bilirkişi incelemesi yapılması", "4. Tanık"])),
    {"numbers": [1, 2], "in_list": [1, 2], "titles_has": {2: ["bilirkişi", "rapor"]}, "issues": []})
# Kısa "2. Bilirkişi raporu" maddesi satır başında olduğu için belge dışı sayılıyor (tasarım) — gerçek bir ek olabilir
add("t18_bilirkisi_raporu_kisa_madde", "1.8", docx_paras(skel([
    "Kira sözleşmesi imzalanmıştır (Ek-1).", "Bilirkişi raporu dosyadadır (Ek-2)."],
    ["EKLER", "1. Kira sözleşmesi", "2. Bilirkişi raporu"])),
    {"numbers": [1, 2], "in_list": [1, 2], "issues": []})

# ------------------------------------------------------------------------------------------- 1.9 tablolar
_ROWS = [("Kira sözleşmesi", "1", "Kira ilişkisi"), ("İhtarname", "2", "Temerrüt"), ("Banka dekontu", "3", "Ödeme")]
_TBL_EXP = {"numbers": [1, 2, 3], "has_table": True, "titles_has": {1: ["kira"], 2: ["ihtar"], 3: ["dekont"]},
            "subjects_has": {1: "Kira ilişkisi", 3: "Ödeme"}}


def _table_doc(d: Path, header: list[str], rows: list[list[str]], pre: Optional[list[str]] = None,
               top_merged: str = "", merge_row: int = -1, auto_first: bool = False,
               body: Optional[list[str]] = None) -> Path:
    doc = Document()
    for t in (body if body is not None else ["AÇIKLAMALAR", "Taraflar arasında uyuşmazlık doğmuştur."]):
        doc.add_paragraph(t)
    doc.add_paragraph("HUKUKİ DELİLLER")
    extra = 1 if top_merged else 0
    tbl = doc.add_table(rows=extra + 1 + len(rows), cols=3)
    if top_merged:
        c = tbl.rows[0].cells[0].merge(tbl.rows[0].cells[2])
        c.text = top_merged
    for c, t in zip(tbl.rows[extra].cells, header):
        c.text = t
    for i, r in enumerate(rows):
        cells = tbl.rows[extra + 1 + i].cells
        if i == merge_row:
            m = cells[1].merge(cells[2])
            m.text = r[1]
            cells[0].text = r[0]
            continue
        for c, t in zip(cells, r):
            c.text = t
        if auto_first:
            cells[0].text = ""
            _auto_num(cells[0])
    doc.save(str(d / "dilekce.docx"))
    return d / "dilekce.docx"


add("t19_tablo_sutun_sirasi", "1.9",
    lambda d: _table_doc(d, ["Belge Niteliği", "Ek No", "İspat Konusu"], [[r[0], r[1], r[2]] for r in _ROWS]),
    _TBL_EXP)
add("t19_tablo_ust_birlesik_baslik", "1.9",
    lambda d: _table_doc(d, ["Ek No", "Belge Niteliği", "İspat Konusu"], [[r[1], r[0], r[2]] for r in _ROWS],
                         top_merged="DELİL LİSTESİ"), _TBL_EXP)
add("t19_tablo_yatay_birlesik_hucre", "1.9",
    lambda d: _table_doc(d, ["Ek No", "Belge Niteliği", "İspat Konusu"],
                         [[r[1], r[0], r[2]] for r in _ROWS], merge_row=1),
    {"numbers": [1, 2, 3], "has_table": True, "titles_has": {1: ["kira"], 3: ["dekont"]}})
add("t19_tablo_word_otomatik_numara", "1.9",
    lambda d: _table_doc(d, ["Sıra No.", "Ne Olduğu", "Neyi Kanıtladığı"],
                         [["", r[0], r[2]] for r in _ROWS], auto_first=True),
    {"numbers": [1, 2, 3], "has_table": True, "titles_has": {1: ["kira"], 2: ["ihtar"], 3: ["dekont"]}})
add("t19_tablo_ile_metin_celiskisi", "1.9",
    lambda d: _table_doc(d, ["Ek No", "Belge Niteliği", "İspat Konusu"],
                         [["1", "Kira sözleşmesi", "Kira"], ["2", "Fatura", "Bedel"]],
                         body=["AÇIKLAMALAR", "Fatura düzenlenmiştir (Ek-1).", "Kira sözleşmesi imzalanmıştır (Ek-2)."]),
    {"conflict": True, "has_table": True})

# ------------------------------------------------------------------------------------------- 1.10 tutarlılık
_KS = "Kira sözleşmesi imzalanmıştır"
add("t110_mukerrer", "1.10", docx_paras([f"{_KS} (EK-1).", "İhtarname gönderilmiştir (EK-1).",
                                          "Fatura kesilmiştir (EK-2)."]),
    {"count": 3, "issues": ["duplicate_number"], "new_numbers": {"sözleşme": 1, "ihtarname": 2, "fatura": 3}})
add("t110_atlama", "1.10", docx_paras([f"{_KS} (EK-1).", "Fatura kesilmiştir (EK-3)."]),
    {"numbers": [1, 3], "issues": ["skipped_number"], "new_numbers": {"sözleşme": 1, "fatura": 2}})
add("t110_sira_kaymasi", "1.10", docx_paras([f"{_KS} (EK-2).", "İhtarname gönderilmiştir (EK-1).",
                                               "Fatura kesilmiştir (EK-3)."]),
    {"numbers": [1, 2, 3], "issues": ["out_of_order"], "new_numbers": {"sözleşme": 1, "ihtarname": 2, "fatura": 3}})
add("t110_listede_var_metinde_yok", "1.10", docx_paras(skel(
    [f"{_KS} (EK-1)."], ["EKLER", "1. Kira sözleşmesi", "2. Banka dekontu", "3. Fatura"])),
    {"numbers": [1, 2, 3], "issues": ["missing_in_text"], "in_list": [1, 2, 3]})
add("t110_metinde_var_listede_yok", "1.10", docx_paras(skel(
    [f"{_KS} (EK-1).", "İhtarname gönderilmiştir (EK-2).", "Fatura kesilmiştir (EK-3)."],
    ["EKLER", "1. Kira sözleşmesi", "2. İhtarname"])),
    {"numbers": [1, 2, 3], "issues": ["missing_in_list"], "in_list": [1, 2]})
add("t110_tutarli", "1.10", docx_paras(skel(
    [f"{_KS} (EK-1).", "İhtarname gönderilmiştir (EK-2)."], ["EKLER", "1. Kira sözleşmesi", "2. İhtarname"])),
    {"numbers": [1, 2], "issues": []})
add("t110_mukerrer_atlama_birlikte", "1.10", docx_paras([f"{_KS} (EK-1).", "İhtarname gönderilmiştir (EK-1).",
                                                          "Fatura kesilmiştir (EK-4)."]),
    {"count": 3, "issues": ["duplicate_number", "skipped_number"]})

# ------------------------------------------------------------------------------------------- tutarlar
add("t1_tutar_bicimleri", "1.6", docx_paras([
    "Davacı 5.764,00 ABD Doları tutarındaki faturayı sunmuştur (Ek-1).",
    "Ödenen 1.250,50 Amerikan Doları tutarındaki dekont sunulmuştur (Ek-2).",
    "Avans olarak 3.000 Avro ödenmiş, dekontu sunulmuştur (Ek-3).",
    "Bedel olarak 25.000 Türk Lirası ödenmiş, makbuz sunulmuştur (Ek-4)."]),
    {"numbers": [1, 2, 3, 4], "amounts": {1: ["5.764 USD"], 2: ["1.250,50 USD"], 3: ["3.000 EUR"], 4: ["25.000 TL"]}})

# ------------------------------------------------------------------------------------------- 1.14 başlık çıkarımı
_TITLES = [
    ("sevk_irsaliyesi_ve_fatura", "Sevk irsaliyesi ve faturayı Ek-1 olarak sunuyoruz.", 1, "Sevk irsaliyesi ve fatura"),
    ("sevk_irsaliyesi_oneki", "Davalı şirkete teslim edilen sevk irsaliyesi ve faturayı Ek-1 olarak sunuyoruz.", 1,
     "Sevk irsaliyesi ve fatura"),
    ("emsal", "Emsal fatura örneklerini ve emsal excel tablosunu işbu dilekçeye Ek-2 olarak sunuyoruz.", 2,
     "Emsal fatura örnekleri ve emsal excel tablosu"),
    ("sozlesme_delil_listemize", "Sözleşme delil listemize Ek-3 olarak sunulmuştur.", 3, "Sözleşme"),
    ("ek_de_sunulan", "Ek-1'de sunulan sözleşme uyarınca ödeme yapılmıştır.", 1, "Sözleşme"),
    ("kesilen_fatura", "Davalı tarafından kesilen faturayı Ek-8 olarak sunuyoruz.", 8, "Fatura"),
    ("iliskin_basliga_girmez", "Teslimata ilişkin tutanağı Ek-4 olarak sunuyoruz.", 4, "Tutanak"),
]
for _ad, _t, _n, _title in _TITLES:
    add("t114_" + _ad, "1.14", docx_paras([_t]), {"numbers": [_n], "titles_eq": {_n: _title}})

# ------------------------------------------------------------------------------------------- PDF / UDF (1.2–1.4)


def _petition3(tag=lambda n: f"(Ek-{n})") -> list[str]:
    return [
        "17. ASLİYE TİCARET MAHKEMESİ'NE", "DAVACI : KİMYA MERKEZ SAN. VE TİC. LTD. ŞTİ.", "DAVALI : MERİN PTE LTD.",
        "AÇIKLAMALAR", FILL * 3,
        f"Taraflar arasındaki satış sözleşmesi 09.03.2021 tarihinde imzalanmıştır {tag(1)}.", FILL * 3,
        f"Yükün kalitesine ilişkin analiz sertifikası ise ekte sunulmuştur {tag(2)}.", FILL * 3,
        f"Zarar kalemlerini gösteren fatura 05.07.2021 tarihlidir {tag(3)}.", FILL * 2,
        "EKLER", "1. Satış sözleşmesi", "2. Analiz sertifikası", "3. Fatura",
        "SONUÇ VE İSTEM : Davanın kabulüne karar verilmesini saygıyla talep ederiz.",
        "Davacı Vekili Av. Ali Veli"]


_P3 = {"numbers": [1, 2, 3], "in_list": [1, 2, 3], "issues": [], "titles_has": {1: ["sözleşme"], 3: ["fatura"]}}
add("t12_pdf_metinli", "1.2", lambda d: dk.write_text_pdf(_petition3(), d / "dilekce.pdf"), _P3, needs="font")
add("t12_pdf_tireli_ustbilgi", "1.2",
    lambda d: dk.write_text_pdf(_petition3(), d / "dilekce.pdf", hyphenate=True, fontsize=14,
                                header="ÖRNEK AVUKATLIK BÜROSU", footer="Sayfa {n} / {total}"), _P3, needs="font")
add("t12_pdf_ocr_gurultulu_etiket", "1.2",
    lambda d: dk.write_text_pdf(_petition3(lambda n: {1: "(Ek-l)", 2: "(EK - 2)", 3: "(Ek—3)"}[n]),
                                d / "dilekce.pdf"), {"numbers": [1, 2, 3]}, needs="font")
add("t13_pdf_taranmis_ocr", "1.3",
    lambda d: dk.write_scanned_pdf(_petition3(), d / "dilekce.pdf", seed=7, skew=3.0), {"numbers": [1, 2, 3]},
    needs="ocr")
add("t14_udf", "1.4", lambda d: dk.write_udf(_petition3(), d / "dilekce.udf"), _P3)


def _udf_bos(d: Path, p: Path) -> list[str]:
    try:
        pa.read_petition(p)
    except ValueError as e:
        return [] if "okunabilir metin yok" in str(e) else [f"beklenmeyen ValueError: {e}"]
    return ["boş UDF için ValueError beklenirdi"]


add("t14_udf_bos_kabuk", "1.4", lambda d: dk.write_empty_udf(d / "dilekce.udf"), {}, custom=_udf_bos,
    ozel="read_petition ValueError('…okunabilir metin yok…')")

# ------------------------------------------------------------------------------------------- 1.5 izlenen değişiklik


def _tracked_build(d: Path) -> Path:
    doc = Document()
    p = doc.add_paragraph("Sözleşme sunulmuştur ")
    _tracked(p, "del", "(Ek-5)")
    _tracked(p, "ins", "(Ek-1)")
    p = doc.add_paragraph("İhtarname gönderilmiştir (Bkz. Ek-")
    _tracked(p, "del", "7")
    _tracked(p, "ins", "2")
    p.add_run(").")
    doc.save(str(d / "dilekce.docx"))
    return d / "dilekce.docx"


add("t15_izlenen_degisiklik", "1.5", _tracked_build, {"numbers": [1, 2], "issues": []})

# ------------------------------------------------------------------------------------------- 1.12 alıntı görseli


def _png(text: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 34)
    except OSError:
        font = ImageFont.load_default()
    img = Image.new("RGB", (900, 120), "white")
    ImageDraw.Draw(img).text((20, 40), text, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _quote_build(d: Path) -> Path:
    doc = Document()
    doc.add_paragraph("Raporun ilgili kısmı aşağıdadır:")
    doc.add_picture(io.BytesIO(_png("AMBALAJ HASARI TESPITI YAPILMISTIR")))
    doc.add_paragraph("(Bkz. EK-1; Teknik Rapor, s. 4)")
    doc.add_paragraph("Diğer kısım:")
    doc.add_picture(io.BytesIO(_png("NEMLENME SONUCLARI TABLOSU")))
    doc.add_paragraph("(Bkz. EK-2; Teknik Rapor, s. 9)")
    doc.add_paragraph("Görselsiz atıf (Bkz. EK-3; Fatura).")
    doc.save(str(d / "dilekce.docx"))
    return d / "dilekce.docx"


add("t112_alinti_gorseli", "1.12", _quote_build,
    {"numbers": [1, 2, 3], "ocr_quotes": True, "quoted_has": {1: "ambalaj", 2: "nemlenme"}, "quoted_empty": [3]},
    needs="ocr")

# ------------------------------------------------------------------------------------------- 1.11 Word'e yazım


def _digits_only_diff(a: str, b: str) -> bool:
    import re

    return re.sub(r"\d+", "#", a) == re.sub(r"\d+", "#", b)


def _w1(d: Path, p: Path) -> list[str]:
    """Sıra kayması düzeltmesi: etiketler (büyük/küçük harf biçimi korunarak) yeni numarayı alır; yalnız rakamlar
    değişir; kaynak dosya değişmez; yeniden analizde engelleyici sorun kalmaz."""
    from src.parsers.docx_updater import apply_numbering_fix

    diffs: list[str] = []
    before = sha(p)
    a = pa.analyze_petition(p, use_llm=False, ocr_quotes=False)
    if not a.proposed_fix:
        return ["proposed_fix yok (sıra kayması beklenirdi)"]
    out = d / "duzeltilmis.docx"
    apply_numbering_fix(p, a, a.proposed_fix, out)
    if sha(p) != before:
        diffs.append("kaynak dosya değişti")
    old = [x.text for x in Document(str(p)).paragraphs]
    new = [x.text for x in Document(str(out)).paragraphs]
    if len(old) != len(new):
        diffs.append(f"paragraf sayısı değişti {len(old)} -> {len(new)}")
    for i, (o, n) in enumerate(zip(old, new)):
        if not _digits_only_diff(o, n):
            diffs.append(f"paragraf {i}: rakam dışı değişiklik: {o!r} -> {n!r}")
    joined = "\n".join(new)
    for want in ("kira sözleşmesi imzalanmıştır (EK-1)", "ihtarname gönderilmiştir (Ek-2)",
                 "banka dekontu sunulmuştur (EK-3)"):
        if want not in joined:
            diffs.append(f"beklenen metin yok: {want!r}")
    b = pa.analyze_petition(out, use_llm=False, ocr_quotes=False)
    if b.needs_numbering_confirmation or b.proposed_fix:
        diffs.append(f"düzeltme sonrası hâlâ sorun: {[i.type.value for i in b.issues]}")
    if [x.annex_number for x in b.annexes] != [1, 2, 3]:
        diffs.append(f"düzeltme sonrası numaralar {[x.annex_number for x in b.annexes]}")
    return diffs


add("t111_numara_duzeltme_metin", "1.11",
    docx_paras(skel([
        "Taraflar arasındaki kira sözleşmesi imzalanmıştır (EK-2).",
        "Davalıya gönderilen ihtarname gönderilmiştir (Ek-1).",
        "Ödemeyi gösteren banka dekontu sunulmuştur (EK-3)."],
        ["EKLER", "1. Kira sözleşmesi", "2. İhtarname", "3. Banka dekontu"])),
    {}, custom=_w1, ozel="apply_numbering_fix: yalnız rakamlar değişir, etiket biçimi korunur, yeniden analiz temiz")


def _w2_build(d: Path) -> Path:
    doc = Document()
    for t in ["AÇIKLAMALAR", "Kira sözleşmesi imzalanmıştır (Ek-2).", "İhtarname gönderilmiştir (Ek-1).",
              "Banka dekontu sunulmuştur (Ek-3).", "HUKUKİ DELİLLER"]:
        doc.add_paragraph(t)
    tbl = doc.add_table(rows=4, cols=3)
    for c, t in zip(tbl.rows[0].cells, ("Ek No", "Belge Niteliği", "İspat Konusu")):
        c.text = t
    for i, r in enumerate([("2", "Kira sözleşmesi", "Kira"), ("1", "İhtarname", "Temerrüt"),
                           ("3", "Banka dekontu", "Ödeme")], 1):
        for c, t in zip(tbl.rows[i].cells, r):
            c.text = t
    doc.save(str(d / "dilekce.docx"))
    return d / "dilekce.docx"


def _w2(d: Path, p: Path) -> list[str]:
    """Tablo + kayan metin: düzeltmeden sonra tablodaki numaralar metindeki yeni numaralarla uyumlu olmalı."""
    from src.parsers.docx_updater import apply_numbering_fix

    a = pa.analyze_petition(p, use_llm=False, ocr_quotes=False)
    if not a.proposed_fix:
        return ["proposed_fix yok"]
    out = d / "duzeltilmis.docx"
    apply_numbering_fix(p, a, a.proposed_fix, out)
    rows = pa.docx_table_items(Document(str(out)))
    want = {"kira": 1, "ihtar": 2, "dekont": 3}
    diffs = []
    for n, title, _ in rows:
        k = next((k for k in want if k in pa._fold(title)), None)
        if k and want[k] != n:
            diffs.append(f"tabloda {title!r} hâlâ Ek No {n} (metinde artık {want[k]})")
    return diffs


add("t111_numara_duzeltme_tablo", "1.11", _w2_build, {}, custom=_w2,
    ozel="apply_numbering_fix sonrası tablodaki Ek No sütunu metinle uyumlu")


def _w3_build(d: Path) -> Path:
    doc = Document()
    p = doc.add_paragraph("Sözleşme (Bkz. Ek-")
    _tracked(p, "del", "3")
    _tracked(p, "ins", "2")
    p.add_run(") imzalanmıştır.")
    p = doc.add_paragraph("İhtarname (Bkz. Ek-")
    _tracked(p, "del", "9")
    _tracked(p, "ins", "1")
    p.add_run(") gönderilmiştir.")
    doc.save(str(d / "dilekce.docx"))
    return d / "dilekce.docx"


def _w3(d: Path, p: Path) -> list[str]:
    from src.parsers.docx_updater import apply_numbering_fix

    a = pa.analyze_petition(p, use_llm=False, ocr_quotes=False)
    if not a.proposed_fix:
        return ["proposed_fix yok (görünür sıra 2,1 -> kayma beklenirdi)"]
    out = d / "duzeltilmis.docx"
    apply_numbering_fix(p, a, a.proposed_fix, out)
    paras, _, _ = pa.read_petition(out)
    diffs = []
    if "Ek-1" not in paras[0] or "Ek-2" not in paras[1]:
        diffs.append(f"görünür metin beklenen değil: {paras[:2]}")
    from zipfile import ZipFile
    import re

    with ZipFile(out) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    dels = re.findall(r"<w:delText[^>]*>([^<]*)</w:delText>", xml)
    if dels != ["3", "9"]:
        diffs.append(f"silinmiş izli metin bozuldu: {dels}")
    if "Bkz. Ek-" not in xml:
        diffs.append("etiket metni bozuldu")
    return diffs


add("t111_izlenen_degisiklik_duzeltme", "1.11", _w3_build, {}, custom=_w3,
    ozel="w:del içeriği korunur, görünür (w:ins) numara düzelir")


def _w4_build(d: Path) -> Path:
    doc = Document()
    for n in (2, 1):
        p = doc.add_paragraph("Belge sunulmuştur (")
        r = p.add_run("EK-")
        r.bold = True
        r2 = p.add_run(str(n))
        r2.bold = True
        p.add_run(").")
    doc.save(str(d / "dilekce.docx"))
    return d / "dilekce.docx"


def _w4(d: Path, p: Path) -> list[str]:
    from src.parsers.docx_updater import apply_numbering_fix

    a = pa.analyze_petition(p, use_llm=False, ocr_quotes=False)
    if not a.proposed_fix:
        return ["proposed_fix yok"]
    out = d / "duzeltilmis.docx"
    apply_numbering_fix(p, a, a.proposed_fix, out)
    pars = Document(str(out)).paragraphs
    diffs = []
    if [x.text for x in pars] != ["Belge sunulmuştur (EK-1).", "Belge sunulmuştur (EK-2)."]:
        diffs.append(f"metin: {[x.text for x in pars]}")
    for x in pars:
        if not all(r.bold for r in x.runs if r.text in ("EK-", "1", "2")):
            diffs.append(f"kalın biçim kaybolmuş: {[(r.text, r.bold) for r in x.runs]}")
    return diffs


add("t111_bolunmus_run_biciminin_korunmasi", "1.11", _w4_build, {}, custom=_w4,
    ozel="'EK-' ve '2' ayrı kalın run'larda: numara değişince biçim korunur")


def _w5(d: Path, p: Path) -> list[str]:
    from src.parsers.docx_updater import TABLE_HEADERS, TABLE_HEADING, inject_evidence_table

    a = pa.analyze_petition(p, use_llm=False, ocr_quotes=False)
    out = d / "tablolu.docx"
    inject_evidence_table(p, a.annexes, out)
    doc = Document(str(out))
    diffs = []
    texts = [x.text for x in doc.paragraphs]
    if TABLE_HEADING not in texts:
        diffs.append("'Delil Listesi:' başlığı yok")
    if len(doc.tables) != 1:
        return diffs + [f"tablo sayısı {len(doc.tables)}"]
    t = doc.tables[0]
    if tuple(c.text for c in t.rows[0].cells) != TABLE_HEADERS:
        diffs.append(f"başlık satırı {[c.text for c in t.rows[0].cells]}")
    if [r.cells[0].text for r in t.rows[1:]] != ["1.", "2.", "3."]:
        diffs.append(f"Ek No sütunu {[r.cells[0].text for r in t.rows[1:]]}")
    # tablo, SONUÇ başlığından önce olmalı
    body = list(doc.element.body)
    ti = body.index(t._tbl)
    si = next(i for i, e in enumerate(body) if e.tag == qn("w:p") and "SONUÇ" in "".join(e.itertext()))
    if ti > si:
        diffs.append("tablo SONUÇ'tan sonra")
    b = pa.analyze_petition(out, use_llm=False, ocr_quotes=False)
    if not b.has_evidence_table:
        diffs.append("çıktıda tablo delil tablosu olarak tanınmıyor")
    if [x.annex_number for x in b.annexes] != [1, 2, 3]:
        diffs.append(f"yeniden okunan numaralar {[x.annex_number for x in b.annexes]}")
    if pa.docx_table_items(doc)[:1] and pa.docx_table_items(doc)[0][1] != a.annexes[0].title:
        diffs.append("tablodaki ilk ek başlığı analizle uyuşmuyor")
    return diffs


add("t111_delil_tablosu_enjeksiyonu", "1.11", docx_paras(skel([
    "Taraflar arasındaki kira sözleşmesi imzalanmıştır (EK-1).", "Davalıya gönderilen ihtarname tebliğ edilmiştir (EK-2).",
    "Ödemeyi gösteren banka dekontu sunulmuştur (EK-3)."])), {}, custom=_w5,
    ozel="inject_evidence_table: 'Delil Listesi:' + Ek No. | Ne Olduğu | Neyi Kanıtladığı, SONUÇ'tan önce")

# ------------------------------------------------------------------------------------------- 1.15 run_pipeline


def _pipe(ext: str) -> Callable[[Path, Path], list[str]]:
    def run(d: Path, p: Path) -> list[str]:
        from scripts.sentetik.belgeler import fatura, irsaliye, sozlesme, write_doc
        from src.pipeline import PipelineOptions, run_pipeline

        cf = d / "ekler"
        cf.mkdir(exist_ok=True)
        write_doc(sozlesme("S-1", "09.03.2021", "KİMYA MERKEZ", "MERİN PTE LTD", "Kostik soda satışı", "22.000 ton"),
                  cf / "a.pdf", tarama=False)
        write_doc(irsaliye("I-7", "12.03.2021", "KİMYA MERKEZ", "MERİN PTE LTD", "34 ABC 123", "22 ton"),
                  cf / "b.pdf", tarama=False)
        write_doc(fatura("F-5", "05.07.2021", "KİMYA MERKEZ", "MERİN PTE LTD", "Kostik soda", "22 ton", "100",
                         "2.200"), cf / "c.pdf", tarama=False)
        before = sha(p)
        out = d / "cikti"
        res = run_pipeline(p, cf, out, options=PipelineOptions(
            apply_numbering_fix=True, inject_evidence_table=True, use_llm=False, ocr=False, translate=False))
        diffs = []
        if sha(p) != before:
            diffs.append("PDF/UDF dilekçe değiştirilmiş")
        if res.export.merged_pdf is None or not Path(res.export.merged_pdf).exists():
            diffs.append("birleşik PDF üretilmedi")
        if not any("word" in m.lower() for m in res.log):
            diffs.append(f"'dilekçe Word olmadığı için…' notu logda yok: {res.log[-6:]}")
        return diffs
    return run


def _petition_shifted() -> list[str]:
    p = _petition3(lambda n: {1: "(Ek-2)", 2: "(Ek-1)", 3: "(Ek-3)"}[n])
    return p


add("t115_pipeline_pdf_dilekce", "1.15", lambda d: dk.write_text_pdf(_petition_shifted(), d / "dilekce.pdf"), {},
    needs="font", custom=_pipe("pdf"), ozel="run_pipeline(PDF, düzeltme+tablo açık): hata yok, dilekçe değişmez, not düşer")
add("t115_pipeline_udf_dilekce", "1.15", lambda d: dk.write_udf(_petition_shifted(), d / "dilekce.udf"), {},
    custom=_pipe("udf"), ozel="run_pipeline(UDF, düzeltme+tablo açık): hata yok, dilekçe değişmez, not düşer")


# ------------------------------------------------------------------------------------------- ölçüm


def _check(exp: dict, path: Path, include_foreign: Any = False) -> list[str]:
    a = pa.analyze_petition(path, use_llm=False, ocr_quotes=exp.get("ocr_quotes", False),
                            include_foreign=include_foreign)
    diffs: list[str] = []
    nums = sorted({x.annex_number for x in a.annexes})
    if "numbers" in exp and nums != sorted(exp["numbers"]):
        diffs.append(f"ek numaraları {nums} != beklenen {sorted(exp['numbers'])}")
    if "count" in exp and len(a.annexes) != exp["count"]:
        diffs.append(f"ek sayısı {len(a.annexes)} != {exp['count']}")
    if "foreign" in exp:
        got = sorted(r.annex_number for r in a.foreign_references)
        if got != sorted(exp["foreign"]):
            diffs.append(f"şüpheli atıflar {got} != {sorted(exp['foreign'])}")
    if "issues" in exp:
        got = sorted({i.type.value for i in a.issues})
        if got != sorted(exp["issues"]):
            diffs.append(f"issue türleri {got} != {sorted(exp['issues'])}")
    if exp.get("conflict") and not a.issues:
        diffs.append("tablo ↔ metin çelişkisi için hiç uyarı yok")
    if "has_table" in exp and a.has_evidence_table != exp["has_table"]:
        diffs.append(f"has_evidence_table {a.has_evidence_table}")
    if "in_list" in exp:
        got = sorted(x.annex_number for x in a.annexes if x.in_evidence_list)
        if got != sorted(exp["in_list"]):
            diffs.append(f"listedeki ekler {got} != {sorted(exp['in_list'])}")

    def annex(n: int):
        return next((x for x in a.annexes if x.annex_number == n), None)

    for n, kws in (exp.get("titles_has") or {}).items():
        x = annex(int(n))
        if x is None:
            diffs.append(f"EK-{n} yok")
        elif not all(pa._fold(k) in pa._fold(x.title) for k in kws):
            diffs.append(f"EK-{n} başlığı {x.title!r} içinde {kws} yok")
    for n, title in (exp.get("titles_eq") or {}).items():
        x = annex(int(n))
        if x is None:
            diffs.append(f"EK-{n} yok")
        elif x.title != title:
            diffs.append(f"EK-{n} başlığı {x.title!r} != {title!r}")
    for n, s in (exp.get("subjects_has") or {}).items():
        x = annex(int(n))
        if x is None or pa._fold(s) not in pa._fold(x.evidence_subject):
            diffs.append(f"EK-{n} ispat konusu {x.evidence_subject if x else None!r} içinde {s!r} yok")
    for n, am in (exp.get("amounts") or {}).items():
        x = annex(int(n))
        if x is None or not all(m in x.expected_amounts for m in am):
            diffs.append(f"EK-{n} tutarları {x.expected_amounts if x else None} != {am}")
    for n, q in (exp.get("quoted_has") or {}).items():
        x = annex(int(n))
        if x is None or q not in pa._fold(x.quoted_text):
            diffs.append(f"EK-{n} alıntı metni {x.quoted_text[:40] if x else None!r} içinde {q!r} yok")
    for n in exp.get("quoted_empty") or []:
        x = annex(int(n))
        if x is not None and x.quoted_text:
            diffs.append(f"EK-{n} için alıntı metni olmamalıydı: {x.quoted_text[:40]!r}")
    if "new_numbers" in exp:
        plan = pa.plan_renumbering(a)
        for kw, new in exp["new_numbers"].items():
            xs = [x for x in a.annexes if pa._fold(kw) in pa._fold(x.title)]
            if not xs or plan[xs[0].id] != new:
                diffs.append(f"yeni numara {kw!r}: {plan[xs[0].id] if xs else None} != {new}")
    if "after_foreign" in exp and include_foreign is False:
        keys = {pa.foreign_key(a, r) for r in a.foreign_references}
        diffs += ["(şüpheli=bu dilekçenin eki) " + d for d in _check(exp["after_foreign"], path, keys)]
    return diffs


def evaluate(sc: Sc, d: Path) -> list[str]:
    d.mkdir(parents=True, exist_ok=True)
    path = sc.build(d)
    if sc.custom:
        return sc.custom(d, path)
    return _check(sc.exp, path)


def skip_reason(sc: Sc) -> str:
    if sc.needs in ("font", "ocr") and dk.font_file() is None:
        return "Türkçe yazı tipi yok"
    if sc.needs == "ocr":
        from src.parsers import client_folder_indexer as idx

        if not idx.tesseract_available():
            return "Tesseract yok"
    return ""


def write_all(root: Path = DEFAULT_ROOT) -> None:
    for sc in SCENARIOS:
        d = root / sc.ad
        d.mkdir(parents=True, exist_ok=True)
        try:
            sc.build(d)
        except Exception as exc:  # noqa: BLE001
            print(f"{sc.ad}: üretilemedi: {exc}")
            continue
        (d / "beklenen.json").write_text(json.dumps(
            {"plan": sc.plan, "beklenen": sc.exp, "ozel": sc.ozel}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    write_all(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_ROOT)
    print(f"{len(SCENARIOS)} senaryo yazıldı")
