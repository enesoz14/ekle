"""Damga yerleşimi (sayfa boyutu / yönü).

Y2 eki: /Rotate 90–270 sayfalar, sağ üst köşesi tamamen dolu sayfa ve
not (``add_text_annot``) / form alanı (widget) içeren PDF.

Y2b: görünür katmanlar (doldurulmuş form değeri, FreeText)
düzleştirilip çıktıya gömülür; gizli yapışkan notlar ve uygulanmamış karartma
işaretleri atılır, e-imza için uyarı üretilir (``katman_uyarilari``).

Yalnız kodla üretilen yapay PDF'ler (``tmp_path``) kullanılır; gerçek müvekkil
verisi yok. Ölçütler:

* çıktı sayfa boyutu kaynakla aynı,
* ölçeklenmiş özgün içerik kutusunun ölçeği 0,92–0,95 aralığında,
* damga metni görsel sağ üst çeyrekte (üst boş bantta, sağ yarıda),
* damga rengi (200, 0, 0) → span rengi ``0xC80000``,
* damga kutusu ölçeklenmiş özgün içerikle kesişmiyor.
"""

from __future__ import annotations

import pymupdf
import pytest

from src.models.schemas import STAMP_RGB, ExportConfig
from src.pdf_engine import translator_stamper as ts

#: (genişlik, yükseklik) — punto
SAYFA_BOYUTLARI = {
    "a4_dikey": (595.0, 842.0),
    "a4_yatay": (842.0, 595.0),
    "a3": (842.0, 1191.0),
    "letter": (612.0, 792.0),
}

ICERIK = "ORNEK ICERIK SATIRI 12345"
DAMGA = "EK-2 Belge No. 1 Orijinal"
#: Doldurulmuş form alanı değeri (Y2b: düzleştirilip çıktıda görünmeli).
#: ASCII: yapay widget görünümü base-14 Helvetica ile üretiliyor; 'ı' bu fontta kodlanamıyor.
FORM_DEGERI = "Ahmet Yilmaz"
#: Görünür FreeText notu (Y2b: düzleştirilip çıktıda görünmeli)
FREETEXT = "ÖDENDİ"


def _spanlar(page: pymupdf.Page, aranan: str) -> list[dict]:
    """Sayfadaki, metni ``aranan`` içeren span'ler."""
    bulunan: list[dict] = []
    for blok in page.get_text("dict")["blocks"]:
        for satir in blok.get("lines", []):
            for span in satir["spans"]:
                if aranan in span["text"]:
                    bulunan.append(span)
    return bulunan


def _kutu(span: dict) -> pymupdf.Rect:
    return pymupdf.Rect(span["bbox"])


def _kaynak_sayfa(w: float, h: float, metin: str = ICERIK):
    """Tek sayfalı yapay kaynak belge; (belge, metin) döner."""
    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.insert_text((40, 60), metin, fontsize=10)
    return doc, metin


def _damga_kenarliklari(page: pymupdf.Page) -> list[dict]:
    """Kırmızı (200/255) çizimler — damga kenarlığı."""
    return [
        d
        for d in page.get_drawings()
        if d.get("color") and abs(d["color"][0] - 200 / 255) < 0.01
    ]


@pytest.mark.parametrize("ad", list(SAYFA_BOYUTLARI))
def test_damga_boyut_olcek_renk_ve_konum(tmp_path, ad):
    """A4 dikey/yatay, A3, Letter: boyut korunur, ölçek 0,92–0,95, damga sağ üstte."""
    w, h = SAYFA_BOYUTLARI[ad]
    cfg = ExportConfig(output_dir=tmp_path)
    s = cfg.page_scale

    src, icerik = _kaynak_sayfa(w, h)
    src_kutu = _kutu(_spanlar(src[0], icerik)[0])

    out = ts.stamp_pages(src, 0, 0, DAMGA, cfg)
    page = out[0]

    # 1) Sayfa boyutu aynı, dönüş sıfırlanmış
    assert page.rotation == 0
    assert (round(page.rect.width, 2), round(page.rect.height, 2)) == (round(w, 2), round(h, 2))

    # 2) Ölçeklenmiş özgün içerik: ölçek 0,92–0,95, yatayda ortalı + alta yaslı
    icerik_span = _spanlar(page, icerik)
    assert len(icerik_span) == 1
    icerik_kutu = _kutu(icerik_span[0])
    assert 0.92 <= icerik_kutu.width / src_kutu.width <= 0.95
    beklenen = pymupdf.Rect(
        src_kutu.x0 * s + w * (1 - s) / 2,
        src_kutu.y0 * s + h * (1 - s),
        src_kutu.x1 * s + w * (1 - s) / 2,
        src_kutu.y1 * s + h * (1 - s),
    )
    for gelen, beklenen_deger in zip(icerik_kutu, beklenen):
        assert abs(gelen - beklenen_deger) < 1.5

    # 3) Damga: rengi (200, 0, 0), görsel sağ üst çeyrekte, üst boş bantta
    assert tuple(STAMP_RGB) == (200, 0, 0)
    damga_span = _spanlar(page, DAMGA)
    assert len(damga_span) == 1
    assert damga_span[0]["color"] == 0xC80000
    damga_kutu = _kutu(damga_span[0])
    assert damga_kutu.x0 > w / 2, (ad, damga_kutu, w)
    assert damga_kutu.y1 < h / 2, (ad, damga_kutu, h)
    assert damga_kutu.y1 <= h * (1 - s) + 0.5, (ad, damga_kutu)
    assert damga_kutu.x1 <= w and damga_kutu.y0 >= 0

    # 4) Damga kutusu ölçeklenmiş özgün içerikle ve içerik metniyle kesişmez
    icerik_alani = ts.scaled_content_rect(page.rect, s)
    assert not damga_kutu.intersects(icerik_alani)
    assert not damga_kutu.intersects(icerik_kutu)

    # 5) Kenarlık çizimi de üst bant içinde
    kenarlar = _damga_kenarliklari(page)
    assert kenarlar
    for cizim in kenarlar:
        assert cizim["rect"].y1 <= h * (1 - s) + 0.5


@pytest.mark.parametrize("ad", ["a4_dikey", "a4_yatay"])
def test_damga_sag_ust_kose_dolu_sayfada_cakismaz(tmp_path, ad):
    """Sağ üst köşeye yakın özgün içerik damgayla çakışmaz (içerik aşağı kaydırılır)."""
    w, h = SAYFA_BOYUTLARI[ad]
    cfg = ExportConfig(output_dir=tmp_path)

    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    ornek = "KOSE METNI"
    page.insert_text((w - 120, 24), ornek, fontsize=9)  # görsel sağ üst köşeye yakın
    src_kutu = _kutu(_spanlar(page, ornek)[0])

    cikti = ts.stamp_pages(doc, 0, 0, DAMGA, cfg)[0]
    kose_span = _spanlar(cikti, ornek)
    damga_kutu = _kutu(_spanlar(cikti, DAMGA)[0])

    assert len(kose_span) == 1
    assert not damga_kutu.intersects(_kutu(kose_span[0]))
    assert not damga_kutu.intersects(ts.scaled_content_rect(cikti.rect, cfg.page_scale))
    # içerik, ölçeklenip alta yaslandığı için bantın altına inmiş olmalı
    assert _kutu(kose_span[0]).y0 > h * (1 - cfg.page_scale) - 1.0
    assert src_kutu.width > 0  # kaynak gerçekten sağda bir metin üretti


@pytest.mark.parametrize("olcek", [0.92, 0.95])
def test_damga_olcek_sinirlarinda_bant_ve_icerik(tmp_path, olcek):
    """page_scale alt/üst sınırında içerik ölçeği ve damga bandı tutarlı."""
    w, h = SAYFA_BOYUTLARI["a4_dikey"]
    cfg = ExportConfig(output_dir=tmp_path, page_scale=olcek)

    src, icerik = _kaynak_sayfa(w, h)
    src_kutu = _kutu(_spanlar(src[0], icerik)[0])

    page = ts.stamp_pages(src, 0, 0, DAMGA, cfg)[0]
    icerik_kutu = _kutu(_spanlar(page, icerik)[0])
    damga_kutu = _kutu(_spanlar(page, DAMGA)[0])

    assert abs(icerik_kutu.width / src_kutu.width - olcek) < 0.01
    assert damga_kutu.y1 <= h * (1 - olcek) + 0.5
    assert not damga_kutu.intersects(ts.scaled_content_rect(page.rect, olcek))
    assert damga_kutu.x0 > w / 2


def test_damga_uzun_metin_dar_sayfada_sigar(tmp_path):
    """Uzun damga metni dar sayfada taşmaz; içerikle çakışmaz."""
    w, h = 300.0, 400.0
    cfg = ExportConfig(output_dir=tmp_path)
    uzun = "EK-12 Belge No. 3 Orijinal - Madde 4/2 ve Ekleri"

    src, icerik = _kaynak_sayfa(w, h)
    page = ts.stamp_pages(src, 0, 0, uzun, cfg)[0]

    damga_span = _spanlar(page, uzun)
    assert len(damga_span) == 1
    damga_kutu = _kutu(damga_span[0])
    assert damga_kutu.x0 >= 0 and damga_kutu.x1 <= w
    assert damga_kutu.y0 >= 0 and damga_kutu.y1 <= h * (1 - cfg.page_scale) + 0.5
    assert not damga_kutu.intersects(_kutu(_spanlar(page, icerik)[0]))
    assert damga_span[0]["size"] >= 4.0


# --------------------------------------------------------------------------- #
# Y2 — 4.4b: döndürülmüş sayfa, dolu köşe, not/imza alanı
# --------------------------------------------------------------------------- #


def _tum_spanlar(page: pymupdf.Page, haric: str = DAMGA) -> list[dict]:
    """Sayfadaki damga dışındaki bütün span'ler (özgün içerik)."""
    bulunan: list[dict] = []
    for blok in page.get_text("dict")["blocks"]:
        for satir in blok.get("lines", []):
            for span in satir["spans"]:
                if span["text"].strip() and haric not in span["text"]:
                    bulunan.append(span)
    return bulunan


@pytest.mark.parametrize("aci", [90, 270])
def test_damga_dondurulmus_sayfada_gorsel_sag_ustte(tmp_path, aci):
    """/Rotate 90 ve 270: damga GÖRSEL sağ üstte, sayfa görsel boyutu korunur."""
    cfg = ExportConfig(output_dir=tmp_path)
    w, h = SAYFA_BOYUTLARI["a4_dikey"]

    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.insert_text((40, 60), ICERIK, fontsize=10)
    page.set_rotation(aci)
    gorsel = page.rect  # /Rotate uygulanmış görünüm dikdörtgeni
    assert (round(gorsel.width), round(gorsel.height)) == (round(h), round(w))

    cikti = ts.stamp_pages(doc, 0, 0, DAMGA, cfg)[0]
    W, H = cikti.rect.width, cikti.rect.height

    # 1) Görsel boyut korunur, dönüş sıfırlanır
    assert cikti.rotation == 0
    assert (round(W), round(H)) == (round(gorsel.width), round(gorsel.height))

    # 2) Özgün içerik kaybolmaz
    assert _spanlar(cikti, ICERIK)

    # 3) Damga görsel sağ üst çeyrekte ve üst boş bantta
    damga_span = _spanlar(cikti, DAMGA)
    assert len(damga_span) == 1
    damga_kutu = _kutu(damga_span[0])
    assert damga_kutu.x0 > W / 2, (aci, damga_kutu, W)
    assert damga_kutu.y1 < H / 2, (aci, damga_kutu, H)
    assert damga_kutu.y1 <= H * (1 - cfg.page_scale) + 0.5
    assert damga_kutu.x1 <= W and damga_kutu.x0 >= 0
    # renk ve kenarlık bantta
    assert damga_span[0]["color"] == 0xC80000
    assert not damga_kutu.intersects(ts.scaled_content_rect(cikti.rect, cfg.page_scale))
    kenarlar = _damga_kenarliklari(cikti)
    assert kenarlar
    for cizim in kenarlar:
        assert cizim["rect"].y1 <= H * (1 - cfg.page_scale) + 0.5


def test_damga_tamamen_dolu_sag_ust_kose_cakismaz(tmp_path):
    """Sağ üst köşesi tamamen dolu sayfada damga güvenli boşlukta kalır."""
    cfg = ExportConfig(output_dir=tmp_path)
    w, h = SAYFA_BOYUTLARI["a4_dikey"]
    s = cfg.page_scale

    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    # Üst bandı (damga bölgesi) hem çizim hem metinle tamamen doldur
    page.draw_rect(pymupdf.Rect(0, 0, w, h * (1 - s)), color=(0, 0, 0), fill=(0.8, 0.8, 0.8))
    y = 20.0
    while y < h * (1 - s):
        page.insert_text((w - 200, y), f"DOLU KOSE {int(y)}", fontsize=9)
        y += 20.0
    page.insert_text((40, 300), ICERIK, fontsize=10)

    cikti = ts.stamp_pages(doc, 0, 0, DAMGA, cfg)[0]
    damga_kutu = _kutu(_spanlar(cikti, DAMGA)[0])
    bant = h * (1 - s)

    # 1) Damga üst bantta, sayfa içinde
    assert damga_kutu.y1 <= bant + 0.5
    assert damga_kutu.x0 >= 0 and damga_kutu.x1 <= w

    # 2) Hiçbir özgün içerik span'i damgayla kesişmez (içerik ölçeklenip banda indi)
    spanlar = _tum_spanlar(cikti)
    assert spanlar
    for span in spanlar:
        assert not damga_kutu.intersects(_kutu(span)), (damga_kutu, span["text"])

    # 3) Ölçeklenmiş içerik alanı (dolu köşe dahil) damgayla kesişmez
    assert not damga_kutu.intersects(ts.scaled_content_rect(cikti.rect, s))


def _notlu_pdf(w: float, h: float):
    """İçinde metin notu (annotation) bulunan tek sayfalı yapay PDF."""
    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.insert_text((40, 60), ICERIK, fontsize=10)
    page.add_text_annot((320, 700), "müvekkil notu", icon="Note")
    assert list(page.annots()), "kaynak sayfada not oluşmadı"
    return doc


def _widgetli_pdf(w: float, h: float):
    """İçinde DOLDURULMUŞ metin alanı (widget) bulunan tek sayfalı yapay PDF."""
    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.insert_text((40, 60), ICERIK, fontsize=10)
    widget = pymupdf.Widget()
    widget.field_name = "imza_alani"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.field_value = FORM_DEGERI
    widget.rect = pymupdf.Rect(60, 700, 240, 725)
    page.add_widget(widget)
    doc = pymupdf.open("pdf", doc.tobytes())  # AcroForm'u tazele
    assert list(doc[0].widgets()), "kaynak sayfada form alanı oluşmadı"
    return doc


def _freetext_pdf(w: float, h: float):
    """İçinde görünür FreeText notu bulunan tek sayfalı yapay PDF."""
    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.insert_text((40, 60), ICERIK, fontsize=10)
    page.add_freetext_annot(pymupdf.Rect(60, 680, 260, 710), FREETEXT, fontsize=12)
    assert list(page.annots()), "kaynak sayfada FreeText notu oluşmadı"
    return doc


def _imzali_pdf(w: float, h: float):
    """İçinde imza alanı (imza widget'ı) bulunan tek sayfalı yapay PDF."""
    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.insert_text((40, 60), ICERIK, fontsize=10)
    widget = pymupdf.Widget()
    widget.field_name = "imza"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_SIGNATURE
    widget.rect = pymupdf.Rect(60, 700, 240, 725)
    page.add_widget(widget)
    doc = pymupdf.open("pdf", doc.tobytes())
    assert list(doc[0].widgets()), "kaynak sayfada imza alanı oluşmadı"
    return doc


def _not_sayisi(doc) -> int:
    page = doc[0]
    return len([a for a in page.annots() if a.type[1] in ("Text", "FreeText", "Note")])


def _widget_adlari(doc) -> list[str]:
    return [w.field_name for w in doc[0].widgets()]


def test_damga_gizli_not_ciktiya_alinmaz(tmp_path):
    """Yapışkan (gizli) not çıktıya alınmaz; özgün metin + damga yerinde, uyarı döner."""
    cfg = ExportConfig(output_dir=tmp_path)
    w, h = SAYFA_BOYUTLARI["a4_dikey"]
    src = _notlu_pdf(w, h)
    assert _not_sayisi(src) == 1

    uyarilar = ts.katman_uyarilari(src, 0, 0)
    assert len(uyarilar) == 1 and "yapışkan not" in uyarilar[0], uyarilar

    cikti = ts.stamp_pages(src, 0, 0, DAMGA, cfg)[0]
    doc = cikti.parent
    try:
        assert _spanlar(cikti, ICERIK), "özgün metin kayboldu"
        assert _spanlar(cikti, DAMGA), "damga basılmadı"
        assert _not_sayisi(doc) == 0, f"gizli not çıktıya alındı: {_not_sayisi(doc)}"
    finally:
        doc.close()


def _notlu_pdf_diskte(tmp_path, w: float, h: float):
    """Yapışkan notlu yapay PDF'i diske yazar, gerçek dosya gibi yeniden açar."""
    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.insert_text((40, 60), ICERIK, fontsize=10)
    annot = page.add_text_annot((320, 700), "müvekkil notu", icon="Note")
    annot.set_popup(pymupdf.Rect(60, 500, 360, 620))  # açılır pencere eşleniği (PDF /Popup)
    yol = tmp_path / "notlu.pdf"
    doc.save(str(yol))
    doc.close()
    return pymupdf.open(str(yol))


def test_yapisma_notu_gercek_pdfde_tek_sayilir(tmp_path):
    """Tek yapışkan not → uyarıda '1 adet' yazar (çift sayım yok)."""
    w, h = SAYFA_BOYUTLARI["a4_dikey"]
    src = _notlu_pdf_diskte(tmp_path, w, h)
    try:
        uyarilar = ts.katman_uyarilari(src, 0, 0)
    finally:
        src.close()
    assert len(uyarilar) == 1, uyarilar
    assert uyarilar[0].startswith("1 adet yapışkan not"), uyarilar


class _SahteAnnot:
    """Yalnız `type` bilgisini taşıyan sahte annot (Popup'ın /Annots'ta yazıldığı dosyalar)."""

    def __init__(self, tur: str) -> None:
        self.type = ("", tur)


class _SahteSayfa:
    def __init__(self, annotlar: list[_SahteAnnot]) -> None:
        self._annotlar = annotlar

    def annots(self):
        return list(self._annotlar)

    def widgets(self):
        return []


class _SahteBelge:
    """`katman_uyarilari`nın dokunduğu en küçük belge arayüzü (Document yerine)."""

    def __init__(self, sayfalar: list[_SahteSayfa]) -> None:
        self._sayfalar = sayfalar

    def __len__(self) -> int:
        return len(self._sayfalar)

    def __getitem__(self, i: int) -> _SahteSayfa:
        return self._sayfalar[i]

    def get_sigflags(self) -> int:
        return 0


def test_katman_uyarilari_popup_ile_cift_saymaz():
    """KUSUR-10: Text ile ona bağlı Popup AYNI nottur; sayaç 1 olmalı (Popup sayılmaz)."""
    sayfa = _SahteSayfa([_SahteAnnot("Text"), _SahteAnnot("Popup")])
    uyarilar = ts.katman_uyarilari(_SahteBelge([sayfa]), 0, 0)
    assert len(uyarilar) == 1, uyarilar
    assert uyarilar[0].startswith("1 adet yapışkan not"), uyarilar


def test_katman_uyarilari_ekli_dosya_dogru_ifadeyle_uyarir():
    """D12/KUSUR-15 (kozmetik): FileAttachment 'yapışkan not' DEĞİL 'ekli dosya' diye uyarır."""
    sayfa = _SahteSayfa([_SahteAnnot("FileAttachment")])
    uyarilar = ts.katman_uyarilari(_SahteBelge([sayfa]), 0, 0)
    assert len(uyarilar) == 1, uyarilar
    assert "ekli dosya" in uyarilar[0], uyarilar
    assert "yapışkan not" not in uyarilar[0], uyarilar


def test_katman_uyarilari_turleri_ayri_sayar():
    """Yapışkan not ile ekli dosya ayrı türdür; sayaçlar ve ifadeler karışmamalı."""
    sayfa = _SahteSayfa([_SahteAnnot("Text"), _SahteAnnot("Popup"), _SahteAnnot("FileAttachment"),
                         _SahteAnnot("FileAttachment")])
    uyarilar = ts.katman_uyarilari(_SahteBelge([sayfa]), 0, 0)
    assert len(uyarilar) == 2, uyarilar
    assert uyarilar[0].startswith("1 adet yapışkan not"), uyarilar
    assert uyarilar[1].startswith("2 adet ekli dosya"), uyarilar


def test_damga_doldurulmus_form_degeri_gorunur(tmp_path):
    """Doldurulmuş form değeri düzleşip damgalı çıktıda görünür (içerik kaybı yok)."""
    cfg = ExportConfig(output_dir=tmp_path)
    w, h = SAYFA_BOYUTLARI["a4_dikey"]
    src = _widgetli_pdf(w, h)
    assert _widget_adlari(src)

    cikti = ts.stamp_pages(src, 0, 0, DAMGA, cfg)[0]
    doc = cikti.parent
    try:
        assert _spanlar(cikti, ICERIK), "özgün metin kayboldu"
        assert _spanlar(cikti, DAMGA), "damga basılmadı"
        spanlar = _spanlar(cikti, FORM_DEGERI.split()[0])  # "Ahmet"
        assert spanlar, f"form değeri çıktıda yok: {cikti.get_text()!r}"
        alan = ts.scaled_content_rect(cikti.rect, cfg.page_scale)
        for span in spanlar:  # değer ölçeklenmiş içerik alanının içinde
            kutu = _kutu(span)
            assert kutu.intersects(alan), (kutu, alan)
            assert kutu.y1 <= alan.y1 + 1.0, (kutu, alan)
    finally:
        doc.close()


def test_damga_freetext_notu_duzlesir(tmp_path):
    """Görünür FreeText notu düzleşip çıktı metninde görünür, annot kalmaz."""
    cfg = ExportConfig(output_dir=tmp_path)
    w, h = SAYFA_BOYUTLARI["a4_dikey"]
    src = _freetext_pdf(w, h)
    assert ts.katman_uyarilari(src, 0, 0) == []  # görünür not: uyarı yok

    cikti = ts.stamp_pages(src, 0, 0, DAMGA, cfg)[0]
    doc = cikti.parent
    try:
        assert FREETEXT[-5:] in cikti.get_text(), f"FreeText metni kayboldu: {cikti.get_text()!r}"
        assert _not_sayisi(doc) == 0, "FreeText notu düzleşmedi"
    finally:
        doc.close()


def test_imza_alanli_belgede_uyari_doner(tmp_path):
    """İmza alanı olan PDF için e-imza uyarısı üretilir."""
    w, h = SAYFA_BOYUTLARI["a4_dikey"]
    src = _imzali_pdf(w, h)
    try:
        uyarilar = ts.katman_uyarilari(src, 0, 0)
        assert any("elektronik imza" in u for u in uyarilar), uyarilar
    finally:
        src.close()


def test_stamp_pages_kaynak_belgeye_dokunmaz(tmp_path):
    """stamp_pages kaynak belgenin annot/widget sayısını değiştirmez."""
    cfg = ExportConfig(output_dir=tmp_path)
    w, h = SAYFA_BOYUTLARI["a4_dikey"]
    for src in (_freetext_pdf(w, h), _widgetli_pdf(w, h)):
        try:
            kaynak_not = len(list(src[0].annots() or []))
            kaynak_alan = len(list(src[0].widgets() or []))
            cikti = ts.stamp_pages(src, 0, 0, DAMGA, cfg)[0]
            cikti.parent.close()
            assert len(list(src[0].annots() or [])) == kaynak_not
            assert len(list(src[0].widgets() or [])) == kaynak_alan
        finally:
            src.close()
