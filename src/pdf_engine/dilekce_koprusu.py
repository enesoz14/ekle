"""S27 (P3): birleşik PDF'in başına dilekçeyi ekleme ve dilekçedeki ``EK-N`` atıflarını eklere bağlama.

Bu modül ``uyap_exporter.export`` tarafından İSTEĞE BAĞLI çağrılır (``ExportConfig.include_petition``, varsayılan
KAPALI). Hepsi %100 yereldir; dış servis yoktur. Sayfa indeksleri 0 tabanlı ve kapsayıcıdır.

Akış:
    dilekce_pdf_hazirla(dilekce, calisma_dir)  -> PDF yolu (PDF ise olduğu gibi; docx/doc/rtf/odt Word COM ya da
                                                 LibreOffice ile yerelde çevrilir; udf desteklenmez)
    atiflari_topla(analiz)                      -> [(ek_no, AnnexReference)]
    baglantilari_ekle(doc, ilk, adet, atiflar, hedefler) -> KoprusuSonucu
        Dilekçe sayfalarında her atıf ``page.get_text("words")`` kelime akışı üzerinde aranır (PyMuPDF
        ``search_for`` mantığı; NBSP/Unicode NFC/Türkçe harf katlama, satır sonu bölünmesine ve satır başı
        tireye dayanıklı) ve bulunan dikdörtgene hedef ekin ilk sayfasına LINK_GOTO eklenir.

Gizlilik: günlüğe dilekçe metni/taraf adı yazılmaz, yalnız sayılar.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional, Sequence

import pymupdf

from src.models.schemas import AnnexReference, PetitionAnalysis
from src.parsers import legacy_petition
from src.plat import dosya as plat_dosya

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Dilekçeyi PDF'e hazırlama
# --------------------------------------------------------------------------- #


def secenek_durumu(dilekce: Optional[str | Path]) -> tuple[bool, str]:
    """Çıktı seçeneğinin kullanılabilirliği: ``(uygun, neden)``. Dilekçe PDF ise ya da yerelde PDF'e çevrilebiliyorsa
    uygundur; değilse ``neden`` kullanıcıya gösterilecek Türkçe açıklamadır."""
    if dilekce is None or not str(dilekce):
        return False, "Önce bir dilekçe seçin."
    return legacy_petition.pdf_donusumu_durumu(dilekce)


def dilekce_pdf_hazirla(dilekce: str | Path, calisma_dir: str | Path) -> Path:
    """Dilekçeyi PDF'e hazırlar. PDF ise doğrudan döner (kopyalanmaz). Başarısızsa Türkçe ``ValueError``.

    Dönüşüm ``calisma_dir/dilekce_pdf`` içine yapılır; Word yalnız görünmez, ayrı bir örnek olarak açılır
    (``legacy_petition._convert_with_word``: CoInitialize, zaman aşımı, istisna nesnesi saklamama deseni)."""
    p = Path(dilekce)
    if p.suffix.lower() == ".pdf":
        return p
    if plat_dosya.uzun_mu(p):       # Word/LibreOffice 260+ karakterlik yolu açamaz: kısa adlı kopyadan çevrilir
        try:
            p = plat_dosya.kisa_kopya(p, calisma_dir)
        except OSError as exc:
            raise ValueError("Dilekçe PDF'e çevrilemedi: dosyanın yolu çok uzun. Dilekçeyi daha kısa bir klasöre "
                             "kopyalayıp yeniden deneyin.") from exc
    return legacy_petition.convert_to_pdf(p, Path(calisma_dir) / "dilekce_pdf")


def atiflari_topla(analiz: Optional[PetitionAnalysis]) -> list[tuple[int, AnnexReference]]:
    """Analizdeki her ekin atıflarını ``(ek_no, atıf)`` çiftleri olarak, dilekçe okuma sırasıyla verir."""
    if analiz is None:
        return []
    cift = [(a.annex_number, r) for a in analiz.annexes for r in a.references]
    cift.sort(key=lambda c: (c[1].paragraph_index, c[1].char_start, c[0]))
    return cift


# --------------------------------------------------------------------------- #
# Metin katlama + kelime akışı
# --------------------------------------------------------------------------- #

_TR_KATLA = str.maketrans({
    "ş": "s", "Ş": "s", "ğ": "g", "Ğ": "g", "ı": "i", "İ": "i", "I": "i",
    "ö": "o", "Ö": "o", "ü": "u", "Ü": "u", "ç": "c", "Ç": "c",
})
_TIRELER = str.maketrans({c: "-" for c in "‐‑‒–—―−"})
_GORUNMEZ = dict.fromkeys(map(ord, "­​‌‍⁠﻿"))


def katla(metin: str) -> str:
    """Arama için sıkıştırılmış biçim: NFC, NBSP -> boşluk, Türkçe harf katlama (I/İ/ı/i tek 'i'), küçük harf, tüm
    tire türleri '-', görünmez karakterler ve BÜTÜN boşluklar atılır. (Boşluksuz karşılaştırma satır sonu
    bölünmesini ve 'EK - 1' / 'EK-\\n1' farklarını yutar; sınır denetimi ayrıca yapılır.)"""
    t = unicodedata.normalize("NFC", metin or "").replace(" ", " ")
    t = t.translate(_TR_KATLA).lower().translate(_TIRELER).translate(_GORUNMEZ)
    return "".join(t.split())


@dataclass
class _Sayfa:
    """Bir sayfanın kelime akışı: sıkıştırılmış metin + her kelimenin başlangıç ofseti, dikdörtgeni, satır kimliği."""

    metin: str = ""
    baslangic: list[int] = field(default_factory=list)
    kelimeler: list[tuple[pymupdf.Rect, int, int]] = field(default_factory=list)   # (dikdörtgen, blok, satır)


def _sayfa_akisi(page: pymupdf.Page) -> _Sayfa:
    s = _Sayfa()
    parcalar: list[str] = []
    pos = 0
    for x0, y0, x1, y1, kelime, blok, satir, _no in page.get_text("words", sort=True):
        k = katla(kelime)
        if not k:
            continue
        s.baslangic.append(pos)
        s.kelimeler.append((pymupdf.Rect(x0, y0, x1, y1), int(blok), int(satir)))
        parcalar.append(k)
        pos += len(k)
    s.metin = "".join(parcalar)
    return s


@dataclass
class _Isabet:
    sayfa: int
    dikdortgenler: list[pymupdf.Rect]


def _kelime_no(s: _Sayfa, ofset: int) -> int:
    """Sıkıştırılmış metindeki ofseti içeren kelimenin sırası."""
    lo, hi = 0, len(s.baslangic) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if s.baslangic[mid] <= ofset:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _sinir_tamam(s: _Sayfa, a: int, b: int, igne: str) -> bool:
    """Eşleşme [a, b) kelime sınırında mı? Aranan ifade harf/rakamla başlıyorsa önündeki karakter, harf/rakamla
    bitiyorsa arkasındaki karakter (AYNI kelimede) harf/rakam olmamalı ('EK-1' ≠ 'EK-10' ≠ 'TEK-1')."""
    if igne[0].isalnum() and a > 0:
        i = _kelime_no(s, a)
        if s.baslangic[i] != a and s.metin[a - 1].isalnum():
            return False
    if igne[-1].isalnum() and b < len(s.metin):
        j = _kelime_no(s, b)
        if s.baslangic[j] != b and s.metin[b].isalnum():
            return False
    return True


def _isabetler(sayfalar: Sequence[_Sayfa], igne: str) -> list[_Isabet]:
    """``igne`` (katlanmış) için tüm sayfalardaki isabetler, okuma sırasıyla."""
    if not igne:
        return []
    out: list[_Isabet] = []
    for pi, s in enumerate(sayfalar):
        if not s.metin:
            continue
        bas = 0
        while True:
            a = s.metin.find(igne, bas)
            if a < 0:
                break
            b = a + len(igne)
            bas = a + 1
            if not _sinir_tamam(s, a, b, igne):
                continue
            i0, i1 = _kelime_no(s, a), _kelime_no(s, b - 1)
            satirlar: dict[tuple[int, int], pymupdf.Rect] = {}
            for i in range(i0, i1 + 1):
                r, blok, satir = s.kelimeler[i]
                anahtar = (blok, satir)
                satirlar[anahtar] = (satirlar[anahtar] | r) if anahtar in satirlar else pymupdf.Rect(r)
            out.append(_Isabet(pi, list(satirlar.values())))
            bas = b          # çakışan isabet sayılmaz
    return out


# --------------------------------------------------------------------------- #
# Atıf -> aranacak ifadeler
# --------------------------------------------------------------------------- #

_ETIKET = re.compile(r"(?i)(?<![^\W\d_])(?:ek|ekler|delil|belge|annex|exhibit)\s*[-–—.:]?\s*\(?\s*\d{1,3}\b\)?")


def _adaylar(no: int, ref: AnnexReference) -> list[str]:
    """Bir atıf için sırayla denenecek katlanmış aranacak ifadeler: ham metin -> ham metindeki etiket parçası ->
    standart 'EK-N'."""
    out: list[str] = []

    def ekle(t: str) -> None:
        k = katla(t)
        if k and k not in out:
            out.append(k)

    ekle(ref.raw_text)
    m = _ETIKET.search(unicodedata.normalize("NFC", ref.raw_text or "").replace(" ", " "))
    if m:
        ekle(m.group())
    ekle(f"EK-{no}")
    return out


# --------------------------------------------------------------------------- #
# Bağlantıları ekleme
# --------------------------------------------------------------------------- #


@dataclass
class KoprusuSonucu:
    toplam: int = 0         # bağlanması istenen atıf sayısı
    bulunan: int = 0        # dilekçe sayfalarında bulunup bağlanan atıf
    bulunamayan: int = 0    # dilekçe sayfalarında bulunamayan atıf
    hedefsiz: int = 0       # ekin çıktıda sayfası olmadığı için bağlanamayan atıf (bulunamayan içinde sayılmaz)
    baglanti: int = 0       # eklenen LINK_GOTO sayısı (çok satırlı atıf birden fazla dikdörtgen alır)


_SON: Optional[KoprusuSonucu] = None      # son çalıştırmanın sayıları (arayüz/MCP raporu için; metin içermez)


def son_sonuc() -> Optional[KoprusuSonucu]:
    """En son ``baglantilari_ekle`` çağrısının sayıları (yoksa None)."""
    return _SON


def sonucu_sifirla() -> None:
    """``son_sonuc``'u temizler (yeni dışa aktarmadan önce; eski sayılar yanlış raporlanmasın)."""
    global _SON
    _SON = None


def _kesisir(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    return not (a & b).is_empty


def baglantilari_ekle(doc: pymupdf.Document, ilk_sayfa: int, adet: int,
                      atiflar: Sequence[tuple[int, AnnexReference]],
                      hedefler: Mapping[int, int]) -> KoprusuSonucu:
    """``doc`` içinde ``ilk_sayfa`` ``ilk_sayfa+adet-1`` aralığındaki dilekçe sayfalarına bağlantı ekler.

    ``hedefler``: ek no -> hedef sayfa indeksi (çıktı belgesinde, 0 tabanlı; ara kapak varsa ara kapak).
    Aynı ifadenin k. atfı, dilekçede o ifadenin k. isabetine bağlanır (ek dilekçeye başka bir belgenin eki gibi
    atıflar analizde yoksa fazla isabetler bağlanmadan kalır). Bulunamayan atıf sayısı SAYI olarak günlüğe yazılır."""
    global _SON
    sonuc = _SON = KoprusuSonucu(toplam=len(atiflar))
    if adet <= 0 or not atiflar:
        return sonuc
    sayfalar = [_sayfa_akisi(doc[ilk_sayfa + i]) for i in range(adet)]
    onbellek: dict[str, list[_Isabet]] = {}
    imlec: dict[str, int] = {}
    kullanilan: list[tuple[int, pymupdf.Rect]] = []

    def isabet_al(igne: str) -> Optional[_Isabet]:
        if igne not in onbellek:
            onbellek[igne] = _isabetler(sayfalar, igne)
        liste = onbellek[igne]
        i = imlec.get(igne, 0)
        while i < len(liste):
            h = liste[i]
            i += 1
            if any(p == h.sayfa and _kesisir(r, u) for p, u in kullanilan for r in h.dikdortgenler):
                continue            # başka bir atfın zaten bağlandığı yer
            imlec[igne] = i
            return h
        imlec[igne] = i
        return None

    for no, ref in atiflar:
        hedef = hedefler.get(no)
        if hedef is None:
            sonuc.hedefsiz += 1
            continue
        h: Optional[_Isabet] = None
        for igne in _adaylar(no, ref):
            h = isabet_al(igne)
            if h is not None:
                break
        if h is None:
            sonuc.bulunamayan += 1
            continue
        page = doc[ilk_sayfa + h.sayfa]
        for r in h.dikdortgenler:
            page.insert_link({"kind": pymupdf.LINK_GOTO, "from": r, "page": int(hedef),
                              "to": pymupdf.Point(0, 0), "zoom": 0})
            kullanilan.append((h.sayfa, r))
            sonuc.baglanti += 1
        sonuc.bulunan += 1
    log.info("Dilekçe köprüsü: %d atıf, %d bulundu, %d bulunamadı, %d hedefsiz, %d bağlantı eklendi",
             sonuc.toplam, sonuc.bulunan, sonuc.bulunamayan, sonuc.hedefsiz, sonuc.baglanti)
    return sonuc
